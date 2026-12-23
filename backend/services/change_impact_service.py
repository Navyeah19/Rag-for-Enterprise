"""Enterprise Change Impact & Risk Analyzer.

Advisory-only analysis of proposed changes and hypothetical scenarios against
the existing knowledge base. The service is read-only: it retrieves evidence
through the standard hybrid search stack (semantic + BM25 + RRF + rerank),
derives impacts from that evidence, and never mutates policies, records,
documents, permissions, or systems.

Every impact is traceable to the chunk that supports it and is classified as:

* ``confirmed``  — a scenario-named item is supported by relevant evidence
  in the same sentence or by a matching source title and relevant body content.
* ``inferred``   — retrieved evidence names the affected item but does not
  connect it to the change content; the reasoning is stated on the record.
* ``potential``  — a plausible consequence that still requires validation.
* ``unresolved`` — evidence is missing, ambiguous, or conflicting.

Risk scoring is a documented deterministic heuristic, not a probability model.
Seven explainable factors are evaluated; each applicable factor carries a
severity (0-5), a likelihood (1-5), and an evidence-support level:

    contribution(f) = normalized_weight(f) * (severity / 5) * (likelihood / 5) * 100
    heuristic_risk_score = sum(contributions of assessed factors)   # 0-100

A factor that cannot be assessed is reported as NOT ASSESSED with a null
contribution. Missing information is reported separately as uncertainty and is
never converted into risk, and a low score never implies the scenario is safe.
Verified source documents are excluded from the business impact score.

Evidence confidence (HIGH / MEDIUM / LOW / NOT ASSESSED) is reported separately
from risk and never folded into the score. Scores rank relative risk; they are
not calibrated probabilities and do not predict outcomes.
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
from backend.services import evidence_authority, llm_service
from backend.services.retrieval_models import (
    CONFLICT_CLASS_GENUINE,
    RetrievalResult,
    RetrievedChunk,
    conflict_subject_label,
    detect_conflicts,
    detail_from_chunk,
    evidence_situation,
    is_record_engine_chunk,
)

logger = logging.getLogger(__name__)

# ── Documented risk weights & 7 explainable risk factors ───────────────────

RISK_FACTOR_DEFAULTS: dict[str, dict] = {
    "operational_impact": {
        "name": "Operational impact",
        "description": "What business processes, services, or workflows are interrupted?",
        "default_weight": 0.20,
    },
    "project_delivery_impact": {
        "name": "Project delivery impact",
        "description": "What projects, milestones, or deliverables are delayed or compromised?",
        "default_weight": 0.20,
    },
    "resource_personnel_impact": {
        "name": "Resource and personnel impact",
        "description": "What teams or roles are understaffed, overloaded, or missing skills?",
        "default_weight": 0.15,
    },
    "financial_impact": {
        "name": "Financial impact",
        "description": "What direct costs, penalties, contract fees, or revenue loss could occur?",
        "default_weight": 0.10,
    },
    "security_compliance_impact": {
        "name": "Security and compliance impact",
        "description": "What policies, regulations, certifications, or security postures are compromised?",
        "default_weight": 0.15,
    },
    "dependency_transition_risk": {
        "name": "Dependency and transition risk",
        "description": "How difficult or disruptive is it to transition, replace, or hand over?",
        "default_weight": 0.10,
    },
    "deadline_contractual_risk": {
        "name": "Deadline and contractual risk",
        "description": "Are notice periods, renewal dates, SLA commitments, or delivery deadlines breached?",
        "default_weight": 0.10,
    },
}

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

EVIDENCE_SUPPORT_LEVELS = ("verified", "partial", "unverified")
EVIDENCE_CONFIDENCE_LEVELS = ("HIGH", "MEDIUM", "LOW", "NOT ASSESSED")
IMPACT_CLASSIFICATIONS = ("confirmed", "inferred", "potential", "unresolved")

RISK_LEVEL_BANDS: tuple[tuple[float, str], ...] = (
    (20.0, "LOW"),
    (40.0, "MODERATE"),
    (60.0, "HIGH"),
    (80.0, "VERY HIGH"),
)


def risk_level_for_score(score: float) -> str:
    level = "CRITICAL"
    for threshold, name in RISK_LEVEL_BANDS:
        if score < threshold:
            level = name
            break
    return level


RISK_FORMULA = (
    "Contribution(f) = normalized_weight * (severity / 5) * (likelihood / 5) * 100; "
    "Heuristic Risk Score = sum of contributions from assessed factors in [0, 100]; "
    "factors that cannot be assessed are reported as NOT ASSESSED with no contribution. "
    "Bands: 0-19 LOW, 20-39 MODERATE, 40-59 HIGH, 60-79 VERY HIGH, 80-100 CRITICAL. "
    "Evidence confidence is reported separately and does not distort operational risk."
)

# Stamped into every response so a live report can prove which backend service,
# contract, and risk engine produced it.
CIA_CONTRACT_VERSION = "cia-business-report-v3"
RISK_MODEL_VERSION = "cia-risk-factors-v2"

# ── Extraction constants ────────────────────────────────────────────────────

MAX_QUERIES = 6
MAX_ENTITIES = 12
MAX_CHANGES = 10
MAX_ACTIONS = 12
MAX_KEYWORD_EVIDENCE = 10
EVIDENCE_SNIPPET_CHARS = 320

_CHANGE_VERBS = (
    "change", "replace", "remove", "delete", "add", "introduce", "increase",
    "decrease", "reduce", "expand", "migrate", "deprecate", "retire", "update",
    "upgrade", "downgrade", "rename", "merge", "split", "extend", "revoke",
    "modify", "revise", "switch", "disable", "enable", "reassign", "relocate",
    "move", "scale", "cut", "raise", "transfer", "terminate", "decommission",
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
    ("employee", ("employee", "staff member", "contractor", "individual contributor")),
    ("team", ("team", "department", "division", "directory", "staff", "roster", "org ")),
    ("vendor", ("vendor", "supplier", "provider", "partner")),
    ("contractual_obligation", (
        "contract", "agreement", "service level", "sla", "obligation", "clause",
        "subscription", "licence", "license",
    )),
    ("project", ("project", "program", "portfolio")),
    ("milestone", ("milestone", "deadline", "phase gate")),
    ("deliverable", ("deliverable", "work product", "artifact")),
    ("document", ()),
)

_OWNER_FIELD_RE = re.compile(
    r"^\s*(assigned team|owner|owner role|responsible team|reporting manager|manager|department|team)"
    r"\s*[:\-]\s*(.+?)\s*$",
    re.IGNORECASE,
)

_CODE_ENTITY_RE = re.compile(r"\b[A-Z]{2,6}-?\d{1,6}[A-Za-z]?\b")
_SOURCE_FILE_EXTENSIONS = (
    "pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "md", "csv", "txt",
    "json", "rtf", "odt", "ods", "odp", "png", "jpg", "jpeg", "gif", "svg",
)
_SOURCE_FILE_RE = re.compile(
    r"(?i)(?:[/\\]|\.(?:" + "|".join(_SOURCE_FILE_EXTENSIONS) + r")\b)"
)
# A relationship must be stated, not merely co-mentioned. These cues describe
# how an entity participates in the change (dependency, allocation, ownership,
# obligation) and are required before an impact can be confirmed.
_RELATIONSHIP_CUE_RE = re.compile(
    r"\b(depends?\s+on|used\s+by|uses?|supports?|supported\s+by|includes?|included\s+in|"
    r"allocated|allocation|assigned|responsible\s+for|owns?|owned\s+by|delivers?|"
    r"provided?\s+by|provides?|requires?|affects?|impacts?|runs?\s+on|hosted\s+on|"
    r"migrat\w*|integrat\w*|governs?|governed\s+by|applies\s+to|subject\s+to|"
    r"reports?\s+to|operates?|serves?|covers?|part\s+of|member\s+of|belongs?\s+to|"
    r"manages?|maintains?)\b",
    re.IGNORECASE,
)
_PROPER_PHRASE_RE = re.compile(
    r"\b(?:[A-Z][A-Za-z0-9&/]*)(?:[\s-]+(?:of|the|and|for|&|de)?[\s-]*[A-Z][A-Za-z0-9&/]*)*\b"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")
_FULL_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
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
    if _SECURITY_SCENARIO_RE.search(scenario or ""):
        security_query = (
            "security incident response policy escalation reporting containment "
            "employee responsibilities access control"
        )
        if security_query.lower() not in {query.lower() for query in queries}:
            queries.insert(1 if queries else 0, security_query)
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


def _retrieve_evidence(
    queries: list[str],
    collection_id: str,
    *,
    change_terms: set[str] | None = None,
    scenario: str = "",
) -> tuple[list[RetrievedChunk], list[str], str | None]:
    from backend.services.hybrid_search import hybrid_search_service

    use_semantic = settings.change_impact_use_semantic
    chunks_by_id: dict[str, RetrievedChunk] = {}
    keyword_pool: dict[str, RetrievedChunk] = {}
    errors: list[str] = []
    executed_queries = list(queries)

    def _rank(chunk: RetrievedChunk) -> float:
        return max(
            0.0,
            chunk.rerank_score or 0.0,
            (chunk.rrf_score or 0.0),
        )

    def _run(query: str) -> None:
        try:
            result: RetrievalResult = hybrid_search_service.retrieve(
                query,
                collection_id=collection_id,
                use_semantic=use_semantic,
            )
        except Exception as exc:
            logger.warning("change_impact_retrieval_failed", extra={"error": str(exc)})
            errors.append(str(exc))
        else:
            for chunk in result.chunks:
                chunks_by_id.setdefault(chunk.id, chunk)

        # Reranking keeps only the few best context chunks. For comparative
        # analysis the lexical top list is still evidence: the superseded
        # policy and the handbook sections that a cross-encoder drops are
        # exactly what a version/entitlement comparison needs. Keep those
        # candidates separately and merge only the ones that share two of the
        # change's own terms, so an unrelated BM25 hit cannot enter.
        candidate_search = getattr(hybrid_search_service, "keyword_candidates", None)
        if callable(candidate_search):
            try:
                candidates = candidate_search(query, collection_id=collection_id)
            except Exception as exc:
                logger.warning(
                    "change_impact_keyword_candidates_failed",
                    extra={"error": str(exc), "query": query},
                )
            else:
                for chunk in candidates:
                    keyword_pool.setdefault(chunk.id, chunk)

    def _merge_keyword_candidates() -> None:
        if not change_terms:
            return
        eligible = [
            chunk
            for chunk in keyword_pool.values()
            if chunk.id not in chunks_by_id
            and len(change_terms & _chunk_terms(chunk)) >= 2
        ]
        eligible.sort(key=lambda chunk: chunk.keyword_score or 0.0, reverse=True)
        for chunk in eligible[:MAX_KEYWORD_EVIDENCE]:
            chunks_by_id[chunk.id] = chunk

    for query in queries:
        _run(query)

    if change_terms:
        _merge_keyword_candidates()
        followups = _evidence_followup_queries(
            list(chunks_by_id.values()), change_terms, executed_queries,
        )
        for query in followups:
            if query and query not in executed_queries:
                executed_queries.append(query)
                _run(query)
        _merge_keyword_candidates()

    if errors and not chunks_by_id:
        return [], executed_queries, errors[0]

    ordered = sorted(chunks_by_id.values(), key=_rank, reverse=True)
    return ordered, executed_queries, None


def _evidence_followup_queries(
    chunks: list[RetrievedChunk],
    change_terms: set[str],
    existing_queries: list[str],
) -> list[str]:
    """Queries derived from what the first pass actually retrieved.

    A policy revision often lists its downstream dependants in one sentence
    ("can affect ... balances, approvals, coverage ..."). Those words are
    better retrieval keys than the scenario wording alone, so they become a
    follow-up query. A second query uses terms recurring across the most
    change-linked chunks (for example "carry forward balance") to reach the
    superseded source that the comparison needs.
    """
    records = _downstream_impact_records(chunks, change_terms)
    if not records:
        return []

    existing = {query.strip().lower() for query in existing_queries}
    queries: list[str] = []

    item_tokens: list[str] = []
    for record in records[:2]:
        for label, _category in record["items"]:
            for token in _WORD_RE.findall(label.lower()):
                if len(token) > 2 and token not in _STOPWORD_TERMS:
                    item_tokens.append(token)
    if item_tokens:
        query = " ".join(dict.fromkeys(item_tokens))[:256]
        if query and query.lower() not in existing:
            queries.append(query)

    ranked = sorted(
        chunks,
        key=lambda chunk: (
            len(change_terms & _chunk_terms(chunk)),
            max(chunk.rerank_score or 0.0, chunk.rrf_score or 0.0),
        ),
        reverse=True,
    )[:3]
    counts: dict[str, int] = {}
    for chunk in ranked:
        seen: set[str] = set()
        for token in _WORD_RE.findall((chunk.text or "").lower()):
            if len(token) < 4 or token in _STOPWORD_TERMS or token in seen:
                continue
            seen.add(token)
            counts[token] = counts.get(token, 0) + 1
    recurring = [
        token
        for token, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        if count >= 2
    ][:10]
    if recurring:
        query = " ".join(recurring)
        if query and query.lower() not in existing:
            queries.append(query)

    return queries[:2]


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


def _looks_like_source_filename(value: str) -> bool:
    """A filename or path is a source reference, never a business entity."""
    return bool(_SOURCE_FILE_RE.search((value or "").strip()))


def _entity_matches_person_record(entity: str, chunk: RetrievedChunk | None) -> bool:
    """True only when the entity is the employee ID or name ON this record."""
    if chunk is None or not _is_person_record(chunk):
        return False
    text = chunk.text or ""
    normalized = (entity or "").strip().lower().replace(" ", "-")
    record_id = (_record_field_value(text, "Employee ID") or "").lower().replace(" ", "-")
    if record_id and normalized == record_id:
        return True
    name_match = _PERSON_NAME_LINE_RE.search(text)
    return bool(name_match and name_match.group(1).strip().lower() == (entity or "").strip().lower())


_ENTITY_ROLE_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("contractual_obligation", ("contract", "agreement", "subscription", "licence", "license", "sla")),
    ("project", ("project", "program", "portfolio")),
    ("team", ("team", "department", "division", "group", "unit")),
    ("vendor", ("vendor", "supplier", "provider", "partner")),
    ("system", ("system", "platform", "service", "application")),
    ("milestone", ("milestone", "deadline")),
    ("deliverable", ("deliverable",)),
    ("employee", ("employee", "contractor")),
)

_CONTRACT_HEADING_RE = re.compile(
    r"(?:contract|agreement)\s+([A-Z]{2,6}-?\d{1,6})\s*[—–-]\s*([^.\n]+)",
    re.IGNORECASE,
)

# An entity's own head noun is authoritative. The generic content classifier
# below matches words anywhere in a phrase, so "Vertex Cloud Services contract"
# would otherwise be typed as a system because it contains "service".
_ENTITY_TYPE_PRIORITY: tuple[tuple[str, re.Pattern], ...] = (
    ("contractual_obligation", re.compile(
        r"\b(?:contracts?|agreements?|subscriptions?|licen[cs]es?|sla|"
        r"service[- ]level\s+agreements?|obligations?)\b",
        re.IGNORECASE,
    )),
    ("project", re.compile(
        r"\b(?:projects?|programs?|programmes?|portfolios?|initiatives?)\b",
        re.IGNORECASE,
    )),
    ("team", re.compile(
        r"\b(?:teams?|departments?|divisions?|groups?|units?)\b",
        re.IGNORECASE,
    )),
    ("employee", re.compile(
        r"\b(?:employees?|contractors?|staff\s+members?)\b",
        re.IGNORECASE,
    )),
    ("milestone", re.compile(r"\b(?:milestones?|deadlines?)\b", re.IGNORECASE)),
    ("deliverable", re.compile(
        r"\b(?:deliverables?|work\s+products?|artifacts?)\b", re.IGNORECASE
    )),
    ("vendor", re.compile(r"\b(?:vendors?|suppliers?)\b", re.IGNORECASE)),
    ("system", re.compile(
        r"\b(?:systems?|platforms?|applications?|services?|infrastructure)\b",
        re.IGNORECASE,
    )),
)


def _explicit_entity_role(entity: str) -> str | None:
    """Read the entity type from the noun that names what the entity is."""
    for entity_type, pattern in _ENTITY_TYPE_PRIORITY:
        if pattern.search(entity or ""):
            return entity_type
    return None


def _scenario_role_for(entity: str, scenario: str) -> str | None:
    """Read the entity's organizational role from the scenario's own wording.

    "the AI Engineering department" makes AI Engineering a team; "Project
    Phoenix" makes Phoenix a project. Only an adjacent role word counts, so a
    preposition such as "from Project Phoenix" cannot reclassify the subject.
    """
    if not scenario:
        return None
    entity_pattern = re.escape(entity.lower())
    scenario_lower = scenario.lower()
    for role, cues in _ENTITY_ROLE_CUES:
        cue_pattern = "|".join(re.escape(cue) for cue in cues)
        if re.search(
            rf"\b{entity_pattern}\b\s+(?:{cue_pattern})\b"
            rf"|\b(?:{cue_pattern})\s+{entity_pattern}\b",
            scenario_lower,
        ):
            return role
    return None


def _change_verb_pattern() -> str:
    forms: list[str] = []
    for verb in _CHANGE_VERBS:
        if verb.endswith("e"):
            stem = re.escape(verb[:-1])
            forms.append(rf"{re.escape(verb)}(?:s|d)?|{stem}(?:ing|ed|es)")
        else:
            forms.append(rf"{re.escape(verb)}(?:s|es|ed|ing)?")
    return "|".join(forms)


def _scenario_treats_entity_as_change_object(entity: str, scenario_lower: str) -> bool:
    """Whether the scenario's own change verb acts directly on the entity.

    "terminating vendor contract CNT001" makes CNT001 the object of the change;
    "reassign an employee from Project Phoenix" only names Phoenix as a point
    of departure, so it stays unconfirmed. Filler tokens are limited to
    determiners and domain labels so a person-directed change cannot capture a
    project that merely follows a preposition.
    """
    verbs = _change_verb_pattern()
    fillers = (
        r"(?:the|a|an|our|this|that|these|those|its|their|vendor|supplier|contract|"
        r"agreement|project|team|system|service|platform|policy|department|"
        r"licen[cs]e|subscription|sla)"
    )
    return bool(re.search(
        rf"\b(?:{verbs})\b(?:\s+{fillers}){{0,3}}\s+{re.escape(entity.lower())}\b",
        scenario_lower,
    ))


def _contract_counterparty_of_scenario_target(
    chunk: RetrievedChunk | None, entity: str, scenario_lower: str,
) -> bool:
    """The entity is the counterparty of a contract the scenario directly changes."""
    code = _contract_counterparty(chunk, entity)
    return bool(code and re.search(rf"\b{re.escape(code.lower())}\b", scenario_lower))


def _entity_in_record_role_field(entity: str, chunk: RetrievedChunk | None) -> bool:
    """A structured row places the entity in a labelled organizational field.

    Records arrive flattened (newlines collapsed) and may carry markdown
    emphasis, so emphasis markers are stripped before reading the labelled
    value; the boundary set stops a Department value at the next field.
    """
    if chunk is None:
        return False
    text = re.sub(r"[*_`]", "", chunk.text or "")
    entity_pattern = re.compile(rf"\b{re.escape(entity)}\b", re.IGNORECASE)
    for label in ("Department", "Assigned Team", "Team", "Division", "Role"):
        value = _record_field_value(text, label)
        if value and entity_pattern.search(value):
            return True
    return False


def _contract_counterparty(chunk: RetrievedChunk | None, entity: str) -> str | None:
    """Contract code when the chunk names the entity as that contract's counterparty."""
    if chunk is None:
        return None
    for match in _CONTRACT_HEADING_RE.finditer(chunk.text or ""):
        if match.group(2).strip().lower() == (entity or "").strip().lower():
            return match.group(1)
    return None


def _contract_heading_matches_entity(chunk: RetrievedChunk | None, entity: str) -> bool:
    """Whether a contract heading names the subject of this entity phrase.

    The extracted entity is often "Vertex Cloud Services contract" while the
    record's heading is "Contract CNT001 — Vertex Cloud Services". The trailing
    role noun is not part of the counterparty name.
    """
    if chunk is None:
        return False
    normalized = re.sub(r"\s+", " ", (entity or "").strip().lower())
    normalized = re.sub(
        r"\s+(?:contract|agreement|subscription|licen[cs]e|sla)$", "", normalized
    )
    if not normalized:
        return False
    for match in _CONTRACT_HEADING_RE.finditer(chunk.text or ""):
        subject = match.group(2).strip().lower()
        if subject and (subject == normalized or subject in normalized or normalized in subject):
            return True
    return False


def _entity_type_for(
    entity: str, chunk: RetrievedChunk | None = None, scenario: str = "",
) -> str:
    """Explicit entity type from the entity itself, validated against its record.

    Source filenames stay sources even when they appear in the scenario. Person
    records classify the named person as an employee, never as the project or
    spreadsheet that contains the row. Scenario role words and labelled record
    fields win over the type of the document that happens to contain the entity.
    """
    if _looks_like_source_filename(entity):
        return "evidence_source"
    if _entity_matches_person_record(entity, chunk):
        return "employee"
    explicit_role = _explicit_entity_role(entity)
    if explicit_role:
        return explicit_role
    role = _scenario_role_for(entity, scenario)
    if role:
        return role
    if _entity_in_record_role_field(entity, chunk):
        return "team"
    if _contract_counterparty(chunk, entity):
        return "vendor"
    entity_type = _classify_impact_type(entity, entity)
    if entity_type != "document":
        return entity_type
    if chunk is not None:
        chunk_type = _classify_chunk(chunk)
        # A document's own type must not relabel a business entity: a team
        # named inside a person card is still a team, not an employee.
        if chunk_type not in {"document", "employee"}:
            return chunk_type
    return "business_entity"


def _business_impact_type(
    entity: str, chunk: RetrievedChunk, scenario: str = "",
) -> str:
    """Classify the entity itself first so a project is not labelled by the
    spreadsheet that happens to contain it."""
    return _entity_type_for(entity, chunk, scenario)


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
        "section": detail.get("section"),
        "sheetName": detail.get("sheet_name"),
        "rowNumber": detail.get("row_number"),
        "slideNumber": detail.get("slide_number"),
        "source_type": detail["source_type"],
        "chunk_id": detail["chunk_id"],
    }


_DATE_VALUE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?\b"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"
)
_RECORD_EXCERPT_RE = re.compile(
    r"\b(?:employee\s*id|project\s*(?:id|name|role)|allocation(?:\s*\(%\)|\s*%)?|"
    r"start\s*date|end\s*date|allocation\s+(?:start|end)|assignment\s+status|"
    r"status|sheet)\s*[:=]",
    re.IGNORECASE,
)


def _looks_like_record_excerpt(value: str) -> bool:
    """True when a field value has swallowed neighbouring structured columns.

    A flattened spreadsheet row ("... Reporting Manager: EMP021 Start Date:
    2025-02-01 ...") must not be offered as an owner identity: the owner is
    the code, not the rest of the row.
    """
    if not value:
        return False
    if len(value) > 80 or "|" in value:
        return True
    return bool(_DATE_VALUE_RE.search(value) or _RECORD_EXCERPT_RE.search(value))


def _owner_from_evidence(chunk: RetrievedChunk) -> tuple[str | None, str | None]:
    field_names = r"assigned team|owner role|responsible team|owner|reporting manager|manager|department|team"
    next_field = (
        r"employee\s*id|project\s*(?:id|name|role)|project|role|"
        r"allocation(?:\s*\(%\)|\s*%|\s+percentage)?|allocated|"
        r"start\s*date|end\s*date|allocation\s+(?:start|end)|"
        r"status|assignment\s+status|official\s*email|email|reporting\s*manager|manager"
    )
    match = re.search(
        rf"\b({field_names})\s*[:\-]\s*(.+?)(?=\s+(?:{next_field})\s*[:=]|\s*\n|$)",
        re.sub(r"\s*\|\s*", "\n", chunk.text or ""),
        re.IGNORECASE,
    )
    if match:
        value = match.group(2).strip().strip(".")
        if not _looks_like_record_excerpt(value):
            field_name = match.group(1).strip().title()
            return value, f"{field_name} field in {chunk.filename}"
    return None, None


def _source_basename(filename: str) -> str:
    return re.split(r"[/\\]", filename or "Unknown")[-1]


# Generic role words describe the subject of a change, not a business entity.
# Listing "Employee" as an affected entity would assert an identity the
# evidence has not established.
_GENERIC_ENTITY_TERMS = frozenset(
    {
        "employee", "employees", "staff", "staff member", "staff members",
        "worker", "workers",
        "person", "people", "individual", "individuals", "contractor",
        "contractors", "resource", "resources", "team member", "team members",
        "user", "users", "someone", "anyone",
    }
)


_GENERIC_ENTITY_QUANTIFIERS = frozenset(
    {"all", "any", "every", "each", "some", "most", "both", "no", "the", "a", "an"}
)


def _is_generic_entity(value: str) -> bool:
    normalized = re.sub(r"\s+", " ", (value or "").strip(" .,:;-*'\"")).lower()
    tokens = normalized.split()
    # "All employees" names the same population as "employees", which the
    # evidence has not established as a business entity.
    while len(tokens) > 1 and tokens[0] in _GENERIC_ENTITY_QUANTIFIERS:
        tokens = tokens[1:]
    return " ".join(tokens) in _GENERIC_ENTITY_TERMS


# Common-noun leads that describe the change or a practice rather than a named
# business object ("Employee reassignment", "Resource allocation").
_CONCEPT_ENTITY_LEADS = {
    "employee", "staff", "worker", "person", "individual", "contractor",
    "resource", "resources", "reassignment", "transfer", "allocation",
    "management", "process", "change", "impact", "risk", "business",
    "operational", "deadline", "deadlines", "timeline", "timelines", "skill",
    "skills", "capacity", "workload", "planning", "governance", "approval",
    "review", "project", "projects", "team", "teams", "system", "systems",
    "vendor", "vendors", "policy", "policies", "composition", "distribution",
}


_ENTITY_CONNECTORS = {"and", "of", "the", "for", "to", "in", "on", "with", "a", "an"}


def _is_named_business_entity(value: str, scenario: str = "") -> bool:
    """Whether an extracted phrase names a concrete business object.

    LLM extraction can return a description of the change itself ("Employee
    reassignment"), a generic practice ("Resource allocation"), or a criterion
    list ("Project timelines and deadlines"). Those are not affected business
    entities. A named object carries a proper-noun token ("Project Phoenix"),
    is a registry code (CNT001), or is tied to a role by the scenario's own
    wording.
    """
    entity = re.sub(r"\s+", " ", (value or "").strip(" .,:;-*'\"")).strip()
    if not entity:
        return False
    if _CODE_ENTITY_RE.search(entity):
        return True
    if scenario and _scenario_role_for(entity, scenario):
        return True
    words = entity.split()
    content_words = [
        re.sub(r"[^a-z0-9]", "", word.lower())
        for word in words
        if word.lower() not in _ENTITY_CONNECTORS
    ]
    if content_words and all(word in _CONCEPT_ENTITY_LEADS for word in content_words):
        return False
    role_nouns = {cue for _, cues in _ENTITY_ROLE_CUES for cue in cues}
    if re.sub(r"s$", "", words[-1].lower()) in role_nouns:
        return True
    if len(words) > 1 and any(word[:1].isupper() for word in words[1:]):
        return True
    if re.search(r"\b[A-Z]{2,}\d*\b", entity):
        return True
    return len(words) == 1 and entity[:1].isupper()


# LLM extraction sometimes returns a description of the entity's role in the
# change ("EMP033 (Security Manager) - reporting line change from EMP021 to
# EMP001") instead of the entity itself. Phrase matching then fails against
# every record, so the concrete names and codes inside the description must be
# recovered before retrieval and classification.
_ROLE_TITLE_WORDS = frozenset({
    "manager", "architect", "engineer", "analyst", "director", "lead", "officer",
    "specialist", "administrator", "coordinator", "supervisor", "head",
    "consultant", "developer", "designer", "technician", "associate",
    "executive", "president", "chief", "vp", "svp", "avp", "intern", "trainee",
})
_DESCRIPTIVE_ENTITY_RE = re.compile(r"\s+[-\u2013\u2014]\s+")
# Title adjectives qualify a role noun ("Security Manager", "Cloud Architect").
# They are trimmed with the title so "Project Orion Cloud Architect" becomes
# "Project Orion", while a phrase with no role noun ("Cloud Security") is not
# treated as a title.
_ROLE_TITLE_MODIFIERS = frozenset({
    "senior", "junior", "principal", "staff", "deputy", "assistant", "interim",
    "security", "cloud", "data", "software", "platform", "infrastructure",
    "network", "systems", "technical", "cyber", "information", "operations",
})
_ROLE_TITLE_TOKENS = _ROLE_TITLE_WORDS | _ROLE_TITLE_MODIFIERS


def _is_role_title_phrase(value: str) -> bool:
    words = [
        word.lower().strip(".,()")
        for word in (value or "").split()
        if word.lower() not in _ENTITY_CONNECTORS
    ]
    return (
        bool(words)
        and any(word in _ROLE_TITLE_WORDS for word in words)
        and all(word in _ROLE_TITLE_TOKENS for word in words)
    )


def _trim_role_title_suffix(value: str) -> str:
    """Drop a trailing role title from a named object.

    "Project Orion Cloud Architect" names the project, not the job title.
    The suffix is removed only when at least two named words remain, so a
    standalone title such as "Senior AI Engineer" is left for the caller to
    reject rather than being truncated to a meaningless phrase.
    """
    tokens = value.split()
    suffix_start = len(tokens)
    while suffix_start > 0 and tokens[suffix_start - 1].lower().strip(".,()") in _ROLE_TITLE_TOKENS:
        suffix_start -= 1
    if suffix_start < 2 or suffix_start == len(tokens):
        return value
    return " ".join(tokens[:suffix_start])


def _normalize_scenario_entities(
    extracted: list[str],
    scenario: str,
) -> list[str]:
    """Concrete business objects named by the extraction or the scenario.

    Descriptions and role titles are not entities: "Emp033's reporting line
    change" names EMP033, and "Security Manager" names a role. Codes and proper
    names are kept; the scenario's own wording is scanned as well so an
    extraction that paraphrases away an employee ID cannot hide it.
    """
    candidates: list[str] = list(_heuristic_entities(scenario))
    for entity in extracted:
        cleaned = re.sub(r"\s+", " ", (entity or "").strip(" .,:;-*'\"()"))
        # A clean extraction ("Project Atlas") is already the entity. A
        # parenthetical or dashed description is split into its concrete parts.
        if cleaned and "(" not in cleaned and ")" not in cleaned and not _DESCRIPTIVE_ENTITY_RE.search(cleaned):
            candidates.append(cleaned)
        candidates.extend(_heuristic_entities(entity))

    normalized: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        value = re.sub(r"\s+", " ", (candidate or "").strip(" .,:;-*'\"()"))
        if not value:
            continue
        value = _trim_role_title_suffix(value)
        first_token = value.split()[0].lower()
        if (
            not value
            or _is_generic_entity(value)
            or _is_role_title_phrase(value)
            or _looks_like_source_filename(value)
            or _DESCRIPTIVE_ENTITY_RE.search(value)
            or first_token in _CHANGE_VERBS
            or len(value.split()) > 5
            # "NOT ASSESSED" and other multi-word status labels are
            # instructions, not business objects. A single acronym such as
            # "HRIS" remains a valid entity.
            or (
                len(value.split()) > 1
                and re.fullmatch(r"[A-Z][A-Z\s&/()-]{2,}", value)
                and not _CODE_ENTITY_RE.search(value)
            )
            or not _is_named_business_entity(value, scenario)
        ):
            continue
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(value)
    return normalized[:MAX_ENTITIES]


_MARKDOWN_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?[\s:|-]{4,}\|?\s*$")
_MARKDOWN_MARKER_RE = re.compile(r"(\*\*|__|`{1,3}|^\s{0,3}#{1,6}\s*|^\s*[-*+]\s+)", re.MULTILINE)


def _plain_evidence_text(text: str, limit: int = 260) -> str:
    """Turn retrieved markdown/tabular text into readable prose for the report.

    Raw table separators, heading markers, pipes, and code fences never belong
    in a business explanation; the full source remains available in Audit
    Details and the authenticated preview.
    """
    lines: list[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or _MARKDOWN_TABLE_SEPARATOR_RE.match(line):
            continue
        # Records arrive flattened, so heading markers and separator cells can
        # sit mid-line rather than at a line start.
        line = re.sub(r"(?<!\w)#{1,6}\s*", " ", line)
        line = re.sub(r"\|\s*:?-{3,}:?\s*(?=\||$)", " ", line)
        line = line.replace("|", " · ")
        line = _MARKDOWN_MARKER_RE.sub("", line)
        line = re.sub(r"(?:^|\s)-{3,}(?=\s|$)", " ", line)
        line = re.sub(r"\s+", " ", line).strip(" ·")
        if line:
            lines.append(line)
    plain = " ".join(lines) if lines else re.sub(r"\s+", " ", text or "").strip()
    plain = re.sub(r"\s+", " ", plain).strip()
    if len(plain) <= limit:
        return plain
    return plain[: limit - 1].rstrip() + "…"


def _citation_location_label(citation: dict | None) -> str | None:
    if not citation:
        return None
    parts: list[str] = []
    if citation.get("sheetName"):
        parts.append(f"sheet {citation['sheetName']}")
    if citation.get("rowNumber"):
        parts.append(f"row {citation['rowNumber']}")
    if citation.get("slideNumber"):
        parts.append(f"slide {citation['slideNumber']}")
    if citation.get("section"):
        parts.append(f"section {citation['section']}")
    if citation.get("pageNumber"):
        parts.append(f"page {citation['pageNumber']}")
    elif citation.get("location"):
        return str(citation["location"])
    return ", ".join(parts) or None


def _supporting_sources(
    citation: dict | None,
    excerpt: str | None,
) -> list[dict]:
    """One readable source entry per document/location, never repeated per row."""
    if not citation:
        return []
    location = _citation_location_label(citation)
    key = (
        str(citation.get("documentName") or citation.get("filename") or "").lower(),
        str(location or "").lower(),
    )
    sources = [{
        "documentName": citation.get("documentName") or citation.get("filename"),
        "filename": citation.get("filename") or citation.get("documentName"),
        "location": location,
        "pageNumber": citation.get("pageNumber"),
        "sheetName": citation.get("sheetName"),
        "rowNumber": citation.get("rowNumber"),
        "section": citation.get("section"),
        "excerpt": excerpt or None,
        "citation": citation,
        "_key": key,
    }]
    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for source in sources:
        source_key = source.pop("_key")
        if source_key in seen:
            continue
        seen.add(source_key)
        deduped.append(source)
    return deduped


_IMPACT_CONSEQUENCE = {
    "project": "delivery commitments, milestones, or deadlines may be re-planned",
    "team": "capacity, responsibilities, and coverage may shift",
    "system": "dependent workflows, services, or integrations may be interrupted",
    "integration": "dependent integrations and daily data flows may be interrupted",
    "vendor": "contracted services and transition obligations may be disrupted",
    "contractual_obligation": (
        "contractual obligations, notice terms, and service continuity may be affected"
    ),
    "policy": "governance, approval, or operating requirements may need to be updated",
    "procedure": "the documented operating steps and approvals may need to change",
}


def _impact_consequence(impact_type: str) -> str:
    return _IMPACT_CONSEQUENCE.get(
        impact_type, "normal operations may be disrupted"
    )


# Entries built from a specific, already-cited record must quote that record
# rather than a generic allocation roll-up.
_SPECIFIC_EVIDENCE_LINK_BASES = frozenset({
    "reporting_subject",
    "reporting_relationship",
    "reporting_relationship_unverified",
    "reporting_proposed",
    "allocation_dependency",
    "access_policy_trigger",
    "reporting_structure_context",
})


def _allocation_context(entity: str, chunks: list[RetrievedChunk]) -> tuple[str | None, list[str]]:
    """Describe allocation records for an entity without assigning an identity.

    Returns ``(summary_sentence, missing_items)``. Employee names and IDs are
    never named here: the records establish that allocations exist, not that
    any of those people is the subject of the change.
    """
    records: list[dict] = []
    seen: set[tuple[str, str]] = set()
    entity_pattern = re.compile(rf"\b{re.escape(entity.lower())}\b", re.IGNORECASE)
    for chunk in chunks:
        text = chunk.text or ""
        if not entity_pattern.search(text) or not _is_allocation_record(chunk):
            continue
        employee_id = _record_field_value(text, "Employee ID")
        project = _record_field_value(text, "Project", "Project Name") or entity
        allocation = _record_field_value(text, "Allocation", "Allocation Percentage", "Allocated")
        if not allocation:
            allocation_match = _ALLOCATION_FIELD_RE.search(text)
            allocation = allocation_match.group(1) if allocation_match else None
        role = _record_field_value(text, "Role")
        status = _record_field_value(text, "Status", "Assignment Status")
        end_date = _record_field_value(text, "Allocation End", "End Date")
        key = (employee_id or "", project or "")
        if key in seen:
            continue
        seen.add(key)
        records.append({
            "allocation": allocation,
            "role": role,
            "status": status,
            "end_date": end_date,
        })
    if not records:
        return None, []

    percentages = []
    for record in records:
        if record["allocation"]:
            value = record["allocation"].replace("%", "").strip()
            percentages.append(f"{value}%")
    parts = [
        f"Available allocation records identify {len(records)} employee assignment"
        f" record{'s' if len(records) != 1 else ''} for {entity}"
    ]
    if percentages:
        unique_percentages = list(dict.fromkeys(percentages))
        parts.append(f"at recorded allocation levels of {', '.join(unique_percentages[:4])}")
    active = [record["status"] for record in records if record["status"]]
    if active:
        parts.append(f"with status {', '.join(dict.fromkeys(active))[:60]}")
    summary = " ".join(parts) + "."
    missing = [
        "The identity of the employee being transferred.",
        f"Confirmation of whether {entity} depends on the target employee's role or skills.",
    ]
    return summary, missing


def _enrich_impact_explanation(
    impact: dict,
    scenario: str,
    chunks: list[RetrievedChunk],
    chunks_by_id: dict[str, RetrievedChunk],
    target_identity_missing: bool,
) -> None:
    """Attach business-language fields; never invent a relationship or identity."""
    entity = impact.get("affected_item", "this item")
    status = impact.get("status", "unresolved")
    impact_type = impact.get("impact_type", "document")
    chunk = chunks_by_id.get(impact.get("chunk_id"))
    citation = impact.get("citation")
    excerpt = impact.get("evidence")
    clean_excerpt = _plain_evidence_text(excerpt or "", 220) if excerpt else None
    if clean_excerpt:
        # A shared table chunk can lead with a different project's rows. Quote
        # from the entity's own row so "what is known" stays about that entity.
        entity_match = re.search(
            rf"\b{re.escape(entity)}\b", clean_excerpt, re.IGNORECASE
        )
        # Slice only when the chunk carries several record rows. A single row
        # opens with its own label/boilerplate, and cutting there would drop
        # the project and role that make the citation meaningful.
        record_rows = len(re.findall(r"\bEmployee ID\s*:", clean_excerpt, re.IGNORECASE))
        if entity_match and entity_match.start() > 40 and record_rows > 1:
            clean_excerpt = "…" + clean_excerpt[
                max(0, entity_match.start() - 12):
            ].lstrip(" ·")

    # Reporting-line entries already quote the specific record that grounds
    # them, so a generic allocation roll-up would replace that evidence.
    allocation_summary, _ = (None, []) if impact.get("link_basis") in _SPECIFIC_EVIDENCE_LINK_BASES else _allocation_context(entity, chunks)
    known_parts: list[str] = []
    if allocation_summary:
        known_parts.append(allocation_summary)
    if clean_excerpt and not allocation_summary:
        source_name = (citation or {}).get("documentName") or (citation or {}).get("filename")
        if source_name:
            known_parts.append(
                f"The retrieved source {source_name} records: “{clean_excerpt}”"
            )
        else:
            known_parts.append(f"The retrieved evidence records: “{clean_excerpt}”")
    if not known_parts:
        known_parts.append(
            "No retrieved record establishes this entity's relationship to the proposed change."
        )
    if target_identity_missing and impact_type == "project":
        known_parts.append(
            "The records do not identify which employee, if any, is the subject of the "
            "proposed transfer."
        )
    impact["what_is_known"] = " ".join(known_parts)

    consequence = _impact_consequence(impact_type)
    is_vendor_scenario = is_vendor_change_scenario(scenario or "")
    if impact.get("contextual") and impact.get("link_basis") == "reporting_structure_context":
        meaning = (
            f"The allocation register records {entity}'s existing position in the "
            "project's reporting hierarchy. The scenario does not name this employee or "
            "state which relationship is proposed to change, so the effect of the change "
            "on this employee is not established."
        )
        business_consequence = (
            "A reporting-structure change could alter this recorded line, but the change "
            "itself is not stated in the available evidence."
        )
        display_reason = (
            f"{entity} appears in the existing reporting hierarchy; this is contextual "
            "evidence, not a proposed change."
        )
    elif status == "confirmed":
        if is_vendor_scenario and impact_type == "contractual_obligation":
            meaning = (
                "The retrieved evidence directly establishes the contract's service scope "
                "and obligations, so termination would require managing notice, transition, "
                "and service-continuity terms."
            )
            business_consequence = (
                "Terminating the contract would end the recorded service scope; "
                "notice, transition, and service-continuity obligations must still "
                "be managed."
            )
        elif is_vendor_scenario and impact_type in {"vendor", "system"}:
            meaning = (
                f"The retrieved evidence directly establishes that {entity} provides the "
                "services described; operational disruption is a potential consequence if "
                "dependent workflows are not transitioned."
            )
            business_consequence = (
                f"Terminating the contract would remove the services provided by {entity}; "
                f"{consequence}, but which workloads depend on them is not yet established."
            )
        else:
            meaning = (
                f"The retrieved evidence directly connects {entity} to the proposed change, "
                f"so {consequence}. This effect is evidence-backed and can be planned for."
            )
            business_consequence = (
                f"If the change proceeds without coordination, {entity} could be affected "
                f"because {consequence}."
            )
        display_reason = f"Retrieved evidence directly connects {entity} to the proposed change."
    elif impact.get("link_basis") == "documented_workflow":
        meaning = (
            f"The retrieved record documents the current steps of {entity}, which is the "
            "process the proposed change targets. How the change alters each step, its "
            "approvals, or its records is not yet confirmed."
        )
        business_consequence = (
            f"If the workflow is replaced without redesigning those steps, {consequence}."
        )
        display_reason = (
            f"Retrieved evidence documents {entity} as the operating workflow the change targets."
        )
    elif status == "inferred":
        meaning = (
            f"{entity} may be affected if the documented relationship holds, but the "
            "current evidence does not establish that the change reaches it. The impact "
            "should be validated before it is treated as certain."
        )
        business_consequence = (
            f"A possible consequence is that {consequence}, but this is not established "
            "by the current evidence."
        )
        display_reason = (
            f"{entity} appears in the retrieved records, but the link to the change is unclear."
        )
    elif status == "potential":
        meaning = (
            f"{entity} is a possible consequence of the change, but no retrieved record "
            "establishes that the change would actually affect it."
        )
        business_consequence = (
            f"If the possibility materialises, {consequence}; this remains unverified."
        )
        display_reason = f"{entity} is a possible consequence that still requires validation."
    else:
        identity_clause = (
            " Because the target employee is not identified, it is unknown whether their "
            "current work, skills, or allocation would change."
            if target_identity_missing
            else ""
        )
        meaning = (
            f"The effect on {entity} cannot be confirmed from the available evidence."
            f"{identity_clause}"
        )
        business_consequence = (
            "No confirmed business consequence can be stated until this relationship is "
            "validated."
        )
        display_reason = (
            f"The relationship between the proposed change and {entity} is not established."
        )
    impact["what_this_means"] = meaning
    impact["business_consequence"] = business_consequence
    impact["display_reason"] = display_reason

    missing: list[str] = []
    if target_identity_missing and impact_type in {"project", "team"}:
        missing.extend([
            "The identity of the employee being transferred.",
            f"Confirmation of whether {entity} depends on the target employee's role or skills.",
        ])
    if status == "unresolved":
        missing.append(f"Evidence that establishes how the change affects {entity}.")
    elif status == "inferred":
        missing.append(f"Direct evidence linking the change to {entity}.")
    if impact.get("conflict"):
        missing.append("Reconciliation of contradictory source records.")
    impact["missing_information"] = list(dict.fromkeys(item for item in missing if item))[:4]

    supporting = _supporting_sources(citation, clean_excerpt)
    impact["supporting_sources"] = supporting
    impact["evidence_excerpt"] = clean_excerpt
    impact["evidence_status"] = status.upper()


_SOURCE_FORMAT_BY_EXTENSION = {
    ".xlsx": "spreadsheet",
    ".xls": "spreadsheet",
    ".csv": "spreadsheet",
    ".pptx": "presentation",
    ".ppt": "presentation",
    ".docx": "document",
    ".doc": "document",
    ".pdf": "document",
    ".md": "document",
    ".txt": "document",
    ".json": "data",
}


def _evidence_source_type(chunk: RetrievedChunk | None) -> str | None:
    """Classify a cited record by its source format, not its content topic."""
    if chunk is None:
        return None
    metadata = chunk.metadata or {}
    filename = str(metadata.get("filename") or chunk.filename or "")
    extension = str(metadata.get("file_extension") or "")
    if not extension:
        match = re.search(r"(\.[A-Za-z0-9]{1,5})$", filename)
        extension = match.group(1) if match else ""
    extension = extension.lower()
    if extension and not extension.startswith("."):
        extension = f".{extension}"
    source_type = _SOURCE_FORMAT_BY_EXTENSION.get(extension, "document")
    if source_type == "document" and re.search(
        r"(?:minutes|meeting[-_ ]?notes)", filename, re.IGNORECASE
    ):
        return "meeting_minutes"
    return source_type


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
    preserve_evidence_text: bool = False,
) -> dict:
    if evidence_text is not None:
        evidence = (
            re.sub(r"\s+", " ", evidence_text).strip()
            if preserve_evidence_text
            else _clip(evidence_text)
        )
    elif chunk is not None:
        evidence = _evidence_snippet(
            chunk,
            link_terms,
            text_override=text_override,
            focus=affected_item if item_kind == "business_entity" else None,
        )
    else:
        evidence = None
    entry = {
        "id": impact_id,
        "affected_item": affected_item,
        "item_kind": item_kind,
        "source_type": _evidence_source_type(chunk) if item_kind == "evidence_source" else None,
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
    """Require a stated relationship between the scenario entity and the change.

    Keyword co-occurrence is a retrieval signal only. A sentence must both name
    the entity and state how it participates (allocation, dependency,
    ownership, obligation, impact), or a structured record must place the
    entity in a named field. Mere co-mention is never enough to confirm.
    """
    entity_pattern = re.compile(re.escape(entity.lower()), re.IGNORECASE)
    if not entity_pattern.search(scenario_lower):
        return False
    entity_terms = _content_terms([entity])
    # "Reporting Manager" and "Allocation (%)" are field labels that recur in
    # every structured row; a role noun shared with the change phrase cannot
    # confirm that the row is about this change.
    change_specific_terms = (
        change_terms
        - entity_terms
        - _GENERIC_CHANGE_TERMS
        - _CHANGE_DISCOURSE_TERMS
        - _WEAK_SUBJECT_TERMS
    )
    if not change_specific_terms:
        return False
    sentences = _sentences(chunk.text or "")
    if any(
        entity_pattern.search(sentence)
        and _RELATIONSHIP_CUE_RE.search(sentence)
        and bool(change_specific_terms & _content_terms([sentence]))
        for sentence in sentences
    ):
        return True
    if _entity_matches_person_record(entity, chunk):
        return True
    # A structured row that places the entity in a labelled organizational
    # field (Department / Team) establishes its role without naming an
    # individual as the subject of the scenario.
    if _entity_in_record_role_field(entity, chunk):
        return True
    # A registry code (CNT001) that the scenario's own change verb acts on is
    # identified by the record; a named project merely mentioned in the
    # scenario still needs evidence of how the change reaches it.
    if _CODE_ENTITY_RE.search(entity) and _scenario_treats_entity_as_change_object(
        entity, scenario_lower
    ):
        return True
    if _contract_counterparty_of_scenario_target(chunk, entity, scenario_lower):
        return True
    # The scenario's change verb acts on the contract itself, and the record's
    # heading names that same contract (even when the entity carries the role
    # noun "contract" that the heading attaches to the code instead).
    if _contract_heading_matches_entity(chunk, entity) and _scenario_treats_entity_as_change_object(
        entity, scenario_lower
    ):
        return True
    if is_record_engine_chunk(chunk) or _is_allocation_record(chunk):
        text = chunk.text or ""
        # A service/system field says what the record is about. A project or
        # team field only places the entity in an organizational column; the
        # row does not show how the change reaches it, so those fields count
        # only when the scenario's change verb acts on the entity itself.
        system_field = _record_field_value(text, "System", "Service")
        if entity_pattern.search(system_field or ""):
            return True
        if _scenario_treats_entity_as_change_object(entity, scenario_lower):
            organizational_fields = " ".join(
                value or ""
                for value in (
                    _record_field_value(text, "Project", "Project Name"),
                    _record_field_value(text, "Assigned Project"),
                    _record_field_value(text, "Team", "Assigned Team"),
                )
            )
            if entity_pattern.search(organizational_fields):
                return True
    metadata = chunk.metadata or {}
    title = str(metadata.get("document_title") or metadata.get("title") or chunk.document_title or "")
    return bool(
        title
        and entity_pattern.search(title)
        and any(
            _RELATIONSHIP_CUE_RE.search(sentence)
            and change_specific_terms & _content_terms([sentence])
            for sentence in sentences
        )
    )


# Name lines tolerate OCR/markdown/JSON wrapping ("**Name:** Ananya Rao",
# '"name": "Navya Sharma",') as well as plain "Employee Name: Diya Nair".
_PERSON_NAME_LINE_RE = re.compile(
    r"(?:^|\s)[*_>\"'\-]*(?:employee\s+name|full\s+name|(?<!project )name)[*_>\"'\s]*:"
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


def _is_allocation_record(chunk: RetrievedChunk) -> bool:
    """Recognize a person allocation row without treating it as a scenario link."""
    text = chunk.text or ""
    return bool(_EMPLOYEE_ID_RE.search(text) and _ALLOCATION_FIELD_RE.search(text))


def _record_identity_matches_scenario(chunk: RetrievedChunk, scenario: str) -> bool:
    """Require the scenario to name the exact employee ID or person name."""
    text = chunk.text or ""
    record_id = _record_field_value(text, "Employee ID")
    scenario_ids = {value.lower().replace(" ", "-") for value in _EMPLOYEE_ID_RE.findall(scenario or "")}
    if record_id and record_id.lower().replace(" ", "-") in scenario_ids:
        return True
    name_match = _PERSON_NAME_LINE_RE.search(text)
    return bool(name_match and name_match.group(1).strip().lower() in (scenario or "").lower())


def _is_vendor_project_context(chunk: RetrievedChunk) -> bool:
    """Identify vendor registers as context, not proof of workforce impacts."""
    metadata = chunk.metadata or {}
    label = " ".join((
        chunk.filename or "",
        str(metadata.get("document_title") or metadata.get("title") or ""),
    )).casefold()
    return bool(re.search(r"\b(?:vendor|supplier|partner)\b", label))


_VENDOR_CHANGE_RE = re.compile(
    r"\b(terminate|terminating|termination|cancel|cancelling|end|exit|"
    r"decommission|do not renew|not renew|non-renewal)\b",
    re.IGNORECASE,
)
_CONTRACT_SUBJECT_RE = re.compile(
    r"\b(contract|agreement|vendor|supplier|provider|licen[cs]e|subscription|sla)\b",
    re.IGNORECASE,
)
_VENDOR_NAME_TOKEN = r"[A-Z][A-Za-z&]*"
_VENDOR_NAME_RE = re.compile(
    r"(?:contract|agreement)\s+[A-Z]{2,6}-?\d{1,6}\s*[—–-]\s*"
    rf"({_VENDOR_NAME_TOKEN}(?:\s+{_VENDOR_NAME_TOKEN}){{0,4}})",
    re.IGNORECASE,
)
_VENDOR_NAME_FALLBACK_RE = re.compile(
    r"\b[A-Z]{2,6}-?\d{1,6}\s*[—–-]\s*"
    rf"({_VENDOR_NAME_TOKEN}(?:\s+{_VENDOR_NAME_TOKEN}){{0,4}})"
)
_CONTRACT_REF_RE = re.compile(
    r"\b([A-Z]{2,6}-?\d{1,6})\s*[—–-]\s*([^.;:\n]{3,80})"
)


def is_vendor_change_scenario(text: str) -> bool:
    """True when the scenario ends/cancels a contractual relationship.

    Detection is word-based only; no vendor name or contract ID is assumed.
    """
    return bool(_VENDOR_CHANGE_RE.search(text or "") and _CONTRACT_SUBJECT_RE.search(text or ""))


def _vendor_name_from_evidence(chunks: list[RetrievedChunk]) -> str | None:
    """Return the vendor named by a retrieved contract, never a hardcoded name."""
    for chunk in chunks:
        text = re.sub(r"\s+", " ", chunk.text or "")
        match = _VENDOR_NAME_RE.search(text)
        if match:
            return match.group(1).strip()
        match = _VENDOR_NAME_FALLBACK_RE.search(text)
        if match:
            return match.group(1).strip()
        field = _record_field_value(text, "Vendor", "Vendor Name", "Supplier", "Provider")
        if field:
            return field
    return None


def _vendor_scope_chunk(chunks: list[RetrievedChunk]) -> RetrievedChunk | None:
    """The record that actually states the contracted service scope."""
    for chunk in chunks:
        if "service coverage includes" in (chunk.text or "").lower():
            return chunk
    for chunk in chunks:
        text = (chunk.text or "").lower()
        if "contract" in text and re.search(
            r"\b(?:infrastructure|cloud storage|network services?|backup services?)\b",
            text,
        ):
            return chunk
    return None


def _vendor_service_scope(chunks: list[RetrievedChunk]) -> str | None:
    """Describe the contracted service scope only from words present in evidence."""
    for chunk in chunks:
        text = (chunk.text or "").lower()
        if "service coverage includes" in text:
            coverage = text.split("service coverage includes", 1)[1]
            coverage = re.split(r"\.\s|\.$", coverage, maxsplit=1)[0]
            coverage = re.sub(r"\s+", " ", coverage).strip(" .,")
            if coverage:
                return coverage
    terms = []
    for chunk in chunks:
        text = (chunk.text or "").lower()
        terms.extend(
            term for term in ("infrastructure", "cloud storage", "network", "backup",
                              "software", "licensing", "support", "hosting")
            if term in text and term not in terms
        )
    return ", ".join(terms[:4]) or None


_PROJECT_NAME_RE = re.compile(r"\bProject\s+[A-Z][A-Za-z0-9&-]+")
_VENDOR_RELATION_RE = re.compile(
    r"\b(supports?|uses?|depends?\s+on|provided\s+to|provides?\s+to|"
    r"applicable\s+projects?|dependent)\b",
    re.IGNORECASE,
)


def _vendor_contract_ids(
    chunks: list[RetrievedChunk], vendor_name: str | None,
) -> list[str]:
    """Contract IDs the retrieved records attach to this vendor name."""
    if not vendor_name:
        return []
    name_re = re.compile(re.escape(vendor_name), re.IGNORECASE)
    ids: list[str] = []
    for chunk in chunks:
        text = re.sub(r"\s+", " ", chunk.text or "")
        for match in _CONTRACT_REF_RE.finditer(text):
            if name_re.search(match.group(2)) and match.group(1) not in ids:
                ids.append(match.group(1))
    return ids


def _scoped_project_segments(
    text: str, vendor_name: str | None, contract_ids: list[str],
) -> list[str]:
    """Text segments attributable to this vendor's contract rows.

    A register line such as "Applicable projects: ..." carries no contract ID of
    its own, so it belongs to the preceding row until another contract ID starts.
    """
    segments = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
    if contract_ids:
        prefix_match = re.match(r"[A-Za-z]+", contract_ids[0])
        prefix = prefix_match.group(0) if prefix_match else ""
        if prefix:
            id_re = re.compile(rf"\b{prefix}\d{{1,6}}\b", re.IGNORECASE)
            target = {contract_id.upper() for contract_id in contract_ids}
            current: str | None = None
            scoped: list[str] = []
            for segment in segments:
                ids = [match.upper() for match in id_re.findall(segment)]
                if ids:
                    current = ids[0]
                if current in target:
                    scoped.append(segment)
            return scoped
    if vendor_name:
        return [
            segment for segment in segments
            if vendor_name.lower() in segment.lower()
        ]
    return [text]


def _vendor_project_links(chunks: list[RetrievedChunk], vendor_name: str | None) -> list[str]:
    """Projects a retrieved record ties to the vendor through relationship wording.

    Co-mention alone is not a dependency: the sentence must name the vendor (or
    its contract) and use relationship language. Records that explicitly disclaim
    workload proof are ignored, and a chunk that lists several contracts only
    contributes the rows belonging to this vendor's contract.
    """
    links: list[str] = []
    contract_ids = _vendor_contract_ids(chunks, vendor_name)
    for chunk in _vendor_project_link_chunks(chunks, vendor_name):
        for segment in _scoped_project_segments(
            chunk.text or "", vendor_name, contract_ids
        ):
            for project in _PROJECT_NAME_RE.findall(segment):
                if project not in links:
                    links.append(project)
    return links


def _vendor_project_link_chunks(
    chunks: list[RetrievedChunk], vendor_name: str | None,
) -> list[RetrievedChunk]:
    """The records that actually state a vendor-to-project relationship."""
    linked: list[RetrievedChunk] = []
    for chunk in chunks:
        text = chunk.text or ""
        lowered = text.lower()
        if "does not prove" in lowered or "not proof" in lowered:
            continue
        named_vendor = bool(vendor_name and vendor_name.lower() in lowered)
        named_contract = bool(re.search(r"\b(?:contract|vendor)\s+[A-Z0-9][A-Z0-9-]*", text))
        if not (named_vendor or named_contract):
            continue
        if not _VENDOR_RELATION_RE.search(text):
            continue
        if _PROJECT_NAME_RE.search(text):
            linked.append(chunk)
    return linked


_NOTICE_UNIT = r"(?:business\s+days?|calendar\s+days?|days?|weeks?|months?|years?)"
_NOTICE_DURATION_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(
        rf"(?P<number>\d{{1,3}})[-\s]+(?P<unit>{_NOTICE_UNIT})"
        rf"\s*['’]?s?\s*(?:(?:prior|written|advance)\s+){{0,3}}notice\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bnotice(?:\s+period)?\s*(?:of|is|shall\s+be|:)?\s*"
        rf"(?P<number>\d{{1,3}})\s*(?P<unit>{_NOTICE_UNIT})\b",
        re.IGNORECASE,
    ),
)
_NOTICE_CLAUSE_RE = re.compile(
    r"(?m)^\s*(?P<number>\d{1,2}(?:\.\d+)?)\s*[.)]\s+"
    r"(?P<title>[A-Z][A-Za-z0-9 ,&/'()-]{2,60})",
)
_ABSENCE_PLAN_RE = re.compile(
    r"\b(?:no|without|there\s+is\s+no|does\s+not\s+include|not\s+include)\b"
    r"[^.]{0,80}\b(?:migration|rollback|transition)\b[^.]{0,40}\bplans?\b",
    re.IGNORECASE,
)
# An absence statement only describes this transition when it names the
# movement being planned. A generic deployment runbook that lets minor
# releases proceed without a rollback plan says nothing about a vendor exit.
_TRANSITION_SUBJECT_RE = re.compile(
    r"\b(?:migrations?|transitions?|cut-?overs?|hand-?overs?|exits?|exiting|"
    r"terminat\w*|decommission\w*|replac\w*|replacing|vendors?|contracts?|"
    r"services?|platforms?)\b",
    re.IGNORECASE,
)


def _normalize_notice_duration(number: str, unit: str) -> str:
    normalized = re.sub(r"\s+", " ", unit.strip().lower())
    if not normalized.endswith("s"):
        normalized += "s"
    return f"{number} {normalized}"


def _notice_clause_label(text: str) -> str | None:
    match = _NOTICE_CLAUSE_RE.search(text or "")
    if match:
        title = match.group("title").strip().rstrip(".")
        return f"Clause {match.group('number')} — {title}"
    match = re.search(
        r"\b(Section|Clause)\s+(\d+(?:\.\d+)*)\s*[—–:-]?\s*"
        r"([A-Z][A-Za-z0-9 ,&/-]{2,50})",
        text or "",
    )
    if match:
        return f"{match.group(1)} {match.group(2)} — {match.group(3).strip()}"
    return None


def _notice_sentence(text: str, match: re.Match) -> str:
    for sentence in _sentences(text or ""):
        if "notice" in sentence.lower() and match.group(0) in sentence:
            return sentence
    return match.group(0)


def _notice_period_evidence(
    chunks: list[RetrievedChunk],
) -> dict:
    """Verify a notice period only from an explicit duration in retrieved text.

    A record that merely says notice terms must be confirmed from the executed
    contract proves that a notice requirement may exist; it does not establish
    its duration. That distinction is preserved verbatim in the returned status.
    """
    mentions: list[tuple[RetrievedChunk, str]] = [
        (chunk, chunk.text or "")
        for chunk in chunks
        if re.search(r"\bnotice\b", chunk.text or "", re.IGNORECASE)
    ]
    for chunk, text in mentions:
        for pattern in _NOTICE_DURATION_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            detail = detail_from_chunk(chunk)
            clause = _notice_clause_label(text)
            location = _citation_location_label(detail) or clause
            source = detail.get("documentName") or detail.get("filename") or chunk.filename
            return {
                "status": "VERIFIED",
                "duration": _normalize_notice_duration(
                    match.group("number"), match.group("unit")
                ),
                "clause": clause,
                "source": source,
                "location": location,
                "evidence_excerpt": _plain_evidence_text(
                    _notice_sentence(text, match), 220
                ),
                "citation": detail,
                "note": "The retrieved contract clause states the notice duration.",
            }
    if mentions:
        # Prefer a record that discusses termination terms over a passing use
        # of the word "notice" elsewhere in the corpus.
        chunk, text = max(
            mentions,
            key=lambda item: (
                "notice period" in item[1].lower(),
                "terminat" in item[1].lower(),
            ),
        )
        detail = detail_from_chunk(chunk)
        clause = _notice_clause_label(text)
        return {
            "status": "NOT VERIFIED",
            "duration": None,
            "clause": clause,
            "source": detail.get("documentName") or detail.get("filename") or chunk.filename,
            "location": _citation_location_label(detail) or clause,
            "evidence_excerpt": _plain_evidence_text(
                _first_sentence(text) or text, 220
            ),
            "citation": detail,
            "note": (
                "The retrieved records mention a notice requirement but do not state "
                "its duration; no duration is inferred. The notice period is NOT VERIFIED."
            ),
        }
    return {
        "status": "NOT VERIFIED",
        "duration": None,
        "clause": None,
        "source": None,
        "location": None,
        "evidence_excerpt": None,
        "citation": None,
        "note": (
            "No retrieved record states a notice period or termination clause; "
            "the notice period is NOT VERIFIED."
        ),
    }


def _explicit_plan_absence(
    chunks: list[RetrievedChunk],
    vendor_name: str = "",
) -> RetrievedChunk | None:
    """A record that explicitly confirms a migration/rollback plan is absent.

    Absence from the retrieved set is not evidence of absence; only a record
    that states the plan does not exist qualifies. The statement must concern
    this transition: a generic deployment runbook that permits minor releases
    without a verified rollback plan does not establish that the termination
    lacks one.
    """
    vendor_terms = _content_terms([vendor_name]) if vendor_name else set()
    for chunk in chunks:
        for sentence in _sentences(chunk.text or ""):
            if not _ABSENCE_PLAN_RE.search(sentence):
                continue
            if _TRANSITION_SUBJECT_RE.search(sentence) or (
                vendor_terms and vendor_terms & _content_terms([sentence])
            ):
                return chunk
    return None


def _supported_impacts(impacts: list[dict]) -> list[dict]:
    """Business impacts whose relationship is actually evidenced.

    Only confirmed and inferred impacts may contribute to risk; potential and
    unresolved entries are uncertainty, not damage.
    """
    return [
        impact for impact in impacts
        if impact.get("item_kind", "business_entity") != "evidence_source"
        and impact.get("status") in {"confirmed", "inferred"}
        and (impact.get("relationship_supported", True) is not False)
    ]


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
_PERSON_REASSIGNMENT_RE = re.compile(
    r"\b(?:transfer|reassign|relocat)\w*\b.*\b(?:employee|staff\s*member|worker|person|individual|contractor)\b"
    r"|\b(?:employee|staff\s*member|worker|person|individual|contractor)\b.*\b(?:transfer|reassign|relocat)\w*\b",
    re.IGNORECASE,
)
# A reporting-line move names the employee and both managers explicitly
# ("Move EMP033 from reporting to EMP021 to reporting directly to EMP001").
# It is a distinct change shape from a capacity reassignment: the scenario
# supplies the relationship, so only the records can confirm which side of it
# already exists.
_REPORTING_LINE_SCENARIO_RE = re.compile(
    r"\b(?:move|transfer|reassign|relocate|shift|change)\w*\s+"
    r"(?P<employee>[A-Z]{2,6}-?\d{1,6}[A-Za-z]?)\b"
    r"[^.]{0,200}?\bfrom\s+(?:reporting\s+(?:directly\s+)?to\s+)?"
    r"(?P<current>[A-Z]{2,6}-?\d{1,6}[A-Za-z]?)\b"
    r"[^.]{0,200}?\bto\s+(?:reporting\s+(?:directly\s+)?to\s+)?"
    r"(?P<proposed>[A-Z]{2,6}-?\d{1,6}[A-Za-z]?)\b",
    re.IGNORECASE,
)
_ACCESS_REVIEW_TRIGGER_RE = re.compile(
    r"\b(?:employee|role|team|project|designation|department|responsibilit|"
    r"reporting|transfer|employment)\w*\b",
    re.IGNORECASE,
)
# A broad question about a project's reporting structure does not name the
# employee or the proposed relationship. The existing hierarchy can still be
# reported as context, but no impact on any individual may be confirmed.
_REPORTING_STRUCTURE_SCENARIO_RE = re.compile(
    r"\breporting\s+(?:structures?|hierarchy|lines?|relationships?|chains?|"
    r"arrangements?|matrix|map)\b"
    r"|\bwho\s+reports\s+to\s+whom\b",
    re.IGNORECASE,
)
_SECURITY_SCENARIO_RE = re.compile(
    r"\b(?:security\s+incident|incident\s+response|breach|unauthorized\s+access)\b",
    re.IGNORECASE,
)
_RESOURCE_SCENARIO_RE = re.compile(
    # A person-resource analysis needs an action that moves or rebalances
    # capacity. Merely naming "employees", "staff", or "resources" inside a
    # process description ("employee leave management") does not request a
    # reassignment assessment.
    r"\b(?:reassign\w*|transfer\w*|relocat\w*|secondment|seconded|"
    r"allocation\w*|allocated|overallocat\w*|underallocat\w*|"
    r"workload\w*|capacity|headcount|staffing|backfill\w*|"
    r"onboard\w*|offboard\w*|resourcing|resourc(?:e|es|ing|ed)\b)",
    re.IGNORECASE,
)
_EMPLOYEE_ID_RE = re.compile(r"\bEMP[- ]?\d{2,8}\b", re.IGNORECASE)
_ALLOCATION_FIELD_RE = re.compile(
    # Spreadsheet exports label the column "Allocation (%)", while prose
    # records write "Allocation: 100%". Both are the same field.
    r"\b(?:allocation(?:\s*(?:percentage|\(%\)|%))?|allocated)\s*[:=]\s*"
    r"(\d{1,3}(?:\.\d+)?)\s*%?",
    re.IGNORECASE,
)
_STATUS_FIELD_RE = re.compile(r"\b(?:assignment\s+)?status\s*[:=]\s*([^\r\n]+)", re.IGNORECASE | re.MULTILINE)
_RECORD_FIELD_BOUNDARY_RE = (
    r"employee\s*id|employee\s*name|full\s*name|name|official\s*email|email|"
    r"department|reporting\s*manager|manager|assigned\s*team|"
    r"project\s*(?:id|name|role)|project|role|"
    r"skills?|allocation(?:\s*\(%\)|\s*%|\s+percentage)?|allocated|assignment\s+status|status|"
    r"allocation\s+start|allocation\s+end|start\s+date|end\s+date|sheet"
)


def _record_field_value(text: str, *labels: str) -> str | None:
    """Read a labeled value from either line-oriented or flattened row text."""
    label_pattern = "|".join(sorted((re.escape(label) for label in labels), key=len, reverse=True))
    match = re.search(
        rf"(?:^|\s)(?:{label_pattern})\s*[:=]\s*(.+?)"
        rf"(?=\s+(?:{_RECORD_FIELD_BOUNDARY_RE})\s*[:=]|\s*\n|$)",
        text or "",
        re.IGNORECASE | re.MULTILINE,
    )
    return match.group(1).strip().strip(" .") if match else None


_INCIDENT_ID_RE = re.compile(r"\bINC\d{1,6}\b", re.IGNORECASE)
_HISTORICAL_MARKERS = re.compile(
    r"\b(?:historical|previous|past|earlier|former|old|prior|existing|recorded|logged|resolved)\b",
    re.IGNORECASE,
)


def _record_text_for_fields(text: str) -> str:
    """Flatten a rendered table row into one labelled field per line.

    The allocation register arrives in two shapes: a flattened single line and
    a pipe-delimited table render. Field readers need the pipe to act as a
    boundary, otherwise a value swallows the following columns.
    """
    return re.sub(r"\s*\|\s*", "\n", text or "")


def _directory_entries(chunks: list[RetrievedChunk]) -> dict[str, dict]:
    """Employee code -> recorded name/designation from directory rows."""
    entries: dict[str, dict] = {}
    for chunk in chunks:
        text = _record_text_for_fields(chunk.text or "")
        employee = _normalize_employee_code(_record_field_value(text, "Employee ID"))
        if not employee:
            continue
        name_match = _PERSON_NAME_LINE_RE.search(text)
        if not name_match:
            continue
        name = re.sub(r"\s+", " ", name_match.group(1)).strip(" .,;")
        if not name or name.lower() == employee.lower():
            continue
        entries.setdefault(employee, {
            "name": name,
            "designation": _record_field_value(
                text, "Designation", "Job Title", "Position"
            ),
            "citation": _citation_for(chunk),
        })
    return entries


_MIN_REPORTING_CONTEXT_ROWS = 2


def _project_reporting_roster(
    scenario: str,
    chunks: list[RetrievedChunk],
) -> tuple[list[dict], list[str]]:
    """Existing allocation rows for project(s) named in a structure question.

    A reporting-structure question names the project but not the employee whose
    line is proposed to change. The allocation register still records the
    project's current employee-to-manager relationships, which are returned as
    context. Rows are only used when the project is named in the scenario; no
    project, employee, or manager is selected on the scenario's behalf.
    """
    if not _REPORTING_STRUCTURE_SCENARIO_RE.search(scenario or ""):
        return [], []
    # An explicit "Move EMP033 from EMP021 to EMP001" scenario is handled by
    # the reporting-line path, where the records can confirm one named
    # relationship. A scenario that names an employee at all has a subject the
    # generic entity path can assess; only broad structure questions are in
    # scope here.
    if _REPORTING_LINE_SCENARIO_RE.search(scenario or ""):
        return [], []
    if _EMPLOYEE_ID_RE.search(scenario or ""):
        return [], []

    scenario_lower = (scenario or "").lower()
    directory = _directory_entries(chunks)
    records: dict[tuple[str, str], dict] = {}
    for chunk in chunks:
        if not _is_allocation_record(chunk):
            continue
        text = _record_text_for_fields(chunk.text or "")
        employee = _normalize_employee_code(_record_field_value(text, "Employee ID"))
        manager = _normalize_employee_code(_record_field_value(text, "Reporting Manager"))
        project = _record_field_value(text, "Project Name", "Assigned Project")
        if not (employee and manager and project) or employee == manager:
            continue
        project_name = re.sub(r"\s+", " ", project).strip(" .")
        project_key = project_name.lower()
        # The scenario must name the project itself; a shared generic word
        # ("project") is not a project identity.
        if len(project_key) < 4 or project_key not in scenario_lower:
            continue
        key = (employee, project_key)
        if key in records:
            existing = records[key]
            if existing["reporting_manager"].lower() != manager.lower():
                existing["manager_conflict"] = True
                if manager not in existing["alternate_managers"]:
                    existing["alternate_managers"].append(manager)
            continue
        allocation_match = _ALLOCATION_FIELD_RE.search(text)
        role = _record_field_value(text, "Project Role", "Role")
        entry = directory.get(employee, {})
        records[key] = {
            "employee_id": employee,
            "employee_name": entry.get("name"),
            "role": role or entry.get("designation"),
            "project": project_name,
            "allocation_percent": (
                float(allocation_match.group(1)) if allocation_match else None
            ),
            "reporting_manager": manager,
            "record_status": _record_field_value(text, "Status", "Assignment Status"),
            "manager_conflict": False,
            "alternate_managers": [],
            "chunk_id": chunk.id,
            "citation": _citation_for(chunk),
            "evidence": _clip(re.sub(r"\s+", " ", chunk.text or ""), 360),
        }

    if len(records) < _MIN_REPORTING_CONTEXT_ROWS:
        return [], []
    ordered = sorted(
        records.values(), key=lambda record: (record["employee_id"], record["project"])
    )
    projects = sorted({record["project"] for record in ordered})
    return ordered, projects


def _project_reporting_context_impacts(
    scenario_text: str,
    chunks: list[RetrievedChunk],
    change_terms: set[str],
    conflict_sources: set[str],
) -> tuple[list[dict], set[str]]:
    """Surface the recorded hierarchy for a broad reporting-structure question.

    The scenario names a project and asks about its reporting structure without
    naming an employee or a proposed relationship. Every entry therefore states
    the existing relationship recorded in the allocation register and is marked
    contextual: it is evidence of the current organization, not a claim that the
    proposed change affects that employee.
    """
    records, projects = _project_reporting_roster(scenario_text, chunks)
    if not records:
        return [], set()

    roster_codes = {record["employee_id"].lower() for record in records}
    directory = _directory_entries(chunks)
    project_label = projects[0] if len(projects) == 1 else "the named projects"
    impacts: list[dict] = []
    consumed: set[str] = set(roster_codes)

    def _details(record: dict) -> str:
        parts = []
        if record.get("role"):
            parts.append(f"as {record['role']}")
        if record.get("allocation_percent") is not None:
            percentage = record["allocation_percent"]
            parts.append(f"at {percentage:g}% allocation")
        if record.get("record_status"):
            parts.append(f"with assignment status {record['record_status']}")
        return (" " + " ".join(parts)) if parts else ""

    for record in records:
        employee = record["employee_id"]
        identity = record.get("employee_name")
        label = f"{employee} ({identity})" if identity else employee
        manager = record["reporting_manager"]
        if record.get("manager_conflict"):
            relationship = (
                f"The retrieved allocation rows give conflicting reporting managers "
                f"({manager}, {', '.join(record['alternate_managers'])}); the existing "
                "reporting line is not settled."
            )
            linked_manager = None
        else:
            relationship = (
                f"The Project Allocation register lists {label} on {record['project']}"
                f"{_details(record)} reporting to {manager}."
            )
            linked_manager = manager
        reason = (
            f"{relationship} The scenario asks about the project's reporting structure "
            "but does not name this employee or state which reporting relationship is "
            "proposed to change. This is the existing hierarchy recorded in the source, "
            "not a proposed change."
        )
        entry = _impact_entry(
            "", employee, "employee", "inferred", "medium",
            "the allocation register records an existing reporting relationship; the "
            "scenario does not state a proposed change to it",
            reason,
            _chunk_by_id(chunks, record["chunk_id"]),
            change_terms, conflict_sources,
            evidence_text=record["evidence"],
            preserve_evidence_text=True,
            related_to=linked_manager,
        )
        # The change relationship is not established; only the current
        # employee-to-manager relationship is source-backed.
        entry["relationship_supported"] = False
        entry["link_basis"] = "reporting_structure_context"
        entry["contextual"] = True
        entry["contextual_relationship"] = "reports_to"
        entry["contextual_manager"] = linked_manager
        entry["role"] = record.get("role")
        entry["project"] = record["project"]
        entry["reporting_manager"] = manager
        impacts.append(entry)
        consumed.add(employee.lower())
        consumed.add(manager.lower())

    # Managers named inside the roster but not themselves allocation subjects
    # (e.g. the executive the project lead reports to) are part of the recorded
    # hierarchy too. They are cited from the row that names them as manager.
    manager_reports: dict[str, list[dict]] = {}
    for record in records:
        if record["employee_id"].lower() in roster_codes:
            manager = record["reporting_manager"]
            if manager.lower() not in roster_codes:
                manager_reports.setdefault(manager, []).append(record)
    for manager, reports in sorted(manager_reports.items()):
        first = reports[0]
        report_list = ", ".join(record["employee_id"] for record in reports[:6])
        manager_name = (directory.get(manager) or {}).get("name")
        label = f"{manager} ({manager_name})" if manager_name else manager
        reason = (
            f"The Project Allocation register lists {label} as the reporting manager "
            f"for {report_list} on {project_label}. The scenario does not name this "
            "manager or state which relationship is proposed to change; this is existing "
            "organizational context, not a proposed change."
        )
        entry = _impact_entry(
            "", manager, "employee", "inferred", "medium",
            "recorded as a reporting manager in the allocation register; no proposed "
            "change to that relationship is stated",
            reason,
            _chunk_by_id(chunks, first["chunk_id"]),
            change_terms, conflict_sources,
            evidence_text=first["evidence"],
            preserve_evidence_text=True,
        )
        entry["relationship_supported"] = False
        entry["link_basis"] = "reporting_structure_context"
        entry["contextual"] = True
        entry["contextual_relationship"] = "reports_to"
        entry["contextual_manager"] = None
        entry["role"] = None
        entry["project"] = project_label
        entry["reporting_manager"] = None
        impacts.append(entry)
        consumed.add(manager.lower())

    return impacts, consumed


def _chunk_by_id(chunks: list[RetrievedChunk], chunk_id: str | None) -> RetrievedChunk:
    for chunk in chunks:
        if chunk.id == chunk_id:
            return chunk
    return chunks[0]


def _resource_conflict_analysis(scenario: str, chunks: list[RetrievedChunk]) -> dict:
    """Assess only allocation facts explicitly tied to a scenario-named person.

    Missing identity or incomplete status is reported as unable to determine;
    unused percentage is never interpreted as available capacity.
    """
    resource_action = bool(_RESOURCE_SCENARIO_RE.search(scenario or ""))
    reporting_structure = bool(_REPORTING_STRUCTURE_SCENARIO_RE.search(scenario or ""))
    if not resource_action and not reporting_structure:
        return {"status": "NOT APPLICABLE", "records": [], "missing_information": []}
    if reporting_structure and not resource_action:
        # A broad reporting-structure question names no employee and proposes
        # no specific move. The register's existing reporting lines are still
        # relevant capacity context, but they cannot establish a conflict.
        roster, projects = _project_reporting_roster(scenario or "", chunks)
        if not roster:
            return {"status": "NOT APPLICABLE", "records": [], "missing_information": []}
        return {
            "status": "CONTEXT ONLY",
            "records": [],
            "reporting_context_records": roster,
            "reporting_context_project": ", ".join(projects),
            "potentially_relevant_records": [],
            "missing_information": [
                "The employee and the reporting relationship the proposed change applies to.",
                "The proposed new manager or reporting line.",
                "Approved backfill or capacity plan for the affected team.",
            ],
            "explanation": (
                "The allocation register documents the project's current employee-to-manager "
                "relationships. Because the scenario does not name an employee or a proposed "
                "relationship, no individual allocation, overallocation, or capacity conflict "
                "is asserted."
            ),
        }

    scenario_lower = (scenario or "").lower()
    # In a reporting-line move the subject is the employee being moved; the
    # current and proposed managers are named too, but their allocations are
    # not that employee's workload and must not be summed into it.
    reporting_match = _REPORTING_LINE_SCENARIO_RE.search(scenario or "")
    subject_code = (
        _normalize_employee_code(reporting_match.group("employee"))
        if reporting_match else None
    )
    mentioned_ids = {value.lower().replace(" ", "-") for value in _EMPLOYEE_ID_RE.findall(scenario or "")}
    if subject_code:
        mentioned_ids = {subject_code.lower()}
    targeted_records = []
    related_records = []
    seen_target_keys: set[tuple] = set()
    for chunk in chunks:
        text = chunk.text or ""
        record_id = _record_field_value(text, "Employee ID")
        record_id = record_id.upper().replace(" ", "-") if record_id else None
        name_match = _PERSON_NAME_LINE_RE.search(text)
        name = name_match.group(1).strip() if name_match else None
        is_person = _is_person_record(chunk)
        allocation_match = _ALLOCATION_FIELD_RE.search(text)
        project = _record_field_value(text, "Project Name", "Assigned Project", "Project")
        allocation_start = _record_field_value(text, "Allocation Start", "Start Date")
        allocation_end = _record_field_value(text, "Allocation End", "End Date")
        record_status = _record_field_value(text, "Status", "Assignment Status")
        if record_id and allocation_match:
            related_records.append({
                "employee_id": record_id,
                "employee_name": name,
                "role": _record_field_value(text, "Role", "Job Title", "Position"),
                "project": project,
                "allocation_percent": float(allocation_match.group(1)),
                "record_status": record_status,
                "allocation_start": allocation_start,
                "allocation_end": allocation_end,
                "match_status": "unverified",
                "citation": _citation_for(chunk),
                "evidence": _evidence_snippet(chunk, set()),
            })
        if not record_id and not is_person:
            continue
        # Directory names are eligible only when the user explicitly named them.
        explicitly_named = bool(
            (record_id and record_id.lower() in mentioned_ids)
            or (is_person and name and name.lower() in scenario_lower)
        )
        if not explicitly_named:
            continue
        allocation_percent = float(allocation_match.group(1)) if allocation_match else None
        # The same row can arrive twice (flattened record plus rendered table);
        # counting it twice would fabricate overallocation.
        record_key = (
            record_id, project, allocation_percent, allocation_start, allocation_end,
        )
        if record_key in seen_target_keys:
            continue
        seen_target_keys.add(record_key)
        active = bool(record_status and re.search(r"\bactive\b", record_status, re.IGNORECASE))
        targeted_records.append({
            "employee_id": record_id,
            "employee_name": name,
            "project": project,
            "allocation_percent": allocation_percent,
            "record_status": record_status,
            "active_status_verified": active,
            "skills": _record_field_value(text, "Skills", "Skill Set", "Technical Skills"),
            "allocation_start": allocation_start,
            "allocation_end": allocation_end,
            "citation": _citation_for(chunk),
            "evidence": _evidence_snippet(chunk, set()),
        })

    if not mentioned_ids and not targeted_records:
        return {
            "status": "UNABLE TO DETERMINE",
            "target_employee_identity": "not established in evidence",
            "skills_status": "NOT VERIFIED",
            "availability_status": "NOT VERIFIED",
            "existing_allocation_status": "NOT VERIFIED",
            "records": [],
            "potentially_relevant_records": related_records,
            "recorded_active_allocation_total_percent": None,
            "allocation_total_is_complete": False,
            "missing_information": [
                "The target employee identity is missing; retrieved allocation rows are not matched to the proposed reassignment.",
                "Target employee identity not established in evidence; skills, availability, and existing allocation are NOT VERIFIED.",
                "The employee's relevant skills and role fit have not been verified.",
                "Current availability against all active assignments and responsibilities has not been confirmed.",
                "Affected project milestones, dependencies, deadlines, and deliverables have not been verified.",
            ],
            "explanation": "Allocation rows are shown only as potentially relevant records. No employee is selected or assigned to the scenario without an explicit identity match.",
        }
    if not targeted_records:
        return {
            "status": "UNABLE TO DETERMINE",
            "target_employee_identity": "named in scenario but record not found",
            "skills_status": "NOT VERIFIED",
            "availability_status": "NOT VERIFIED",
            "existing_allocation_status": "NOT VERIFIED",
            "records": [],
            "potentially_relevant_records": related_records,
            "recorded_active_allocation_total_percent": None,
            "allocation_total_is_complete": False,
            "missing_information": ["A matching allocation record was not retrieved for the named employee."],
            "explanation": "No capacity or conflict conclusion can be drawn without a matching record.",
        }

    verified_active = [record for record in targeted_records if record["active_status_verified"]]
    with_allocation = [record for record in verified_active if record["allocation_percent"] is not None]
    recorded_active_total = sum(record["allocation_percent"] for record in with_allocation)
    overallocation_detected = bool(recorded_active_total and recorded_active_total > 100)
    if with_allocation and any(record["allocation_percent"] > 0 for record in with_allocation):
        status = "POTENTIAL CONFLICT"
        if overallocation_detected:
            explanation = (
                f"Employee active allocations total {recorded_active_total}%, exceeding 100% capacity. "
                "Overallocation detected; reassigning without backfill or reduction in active commitments risks project delivery."
            )
        else:
            explanation = (
                "The retrieved record shows an active allocation. This is a potential conflict only; "
                "retrieved rows may be incomplete, and the record does not prove reassignment is "
                "impossible or that any unallocated percentage is available."
            )
        missing = [
            "Confirm whether all active assignments and non-project responsibilities are represented before interpreting the recorded total as full workload."
        ]
    else:
        status = "UNABLE TO DETERMINE"
        explanation = "The retrieved allocation evidence does not establish current active capacity."
        missing = ["Current allocation percentage and verified active assignment status."]
    # Skills are only verified when a retrieved record actually states them;
    # finding the employee's allocation record verifies neither their skills
    # nor their fit for the proposed assignment.
    skills_evidence = [
        record["skills"] for record in targeted_records
        if (record.get("skills") or "").strip()
    ]
    if not skills_evidence:
        missing = [*missing, "The employee's relevant skills and role fit have not been verified."]
    return {
        "status": status,
        "target_employee_identity": "established",
        "skills_status": "VERIFIED" if skills_evidence else "NOT VERIFIED",
        "verified_skills": ", ".join(dict.fromkeys(skills_evidence)) or None,
        "availability_status": "ACTIVE" if verified_active else "UNKNOWN",
        "existing_allocation_status": "ALLOCATED" if with_allocation else "UNALLOCATED",
        "overallocation_detected": overallocation_detected,
        "records": targeted_records,
        "potentially_relevant_records": [],
        "recorded_active_allocation_total_percent": recorded_active_total if with_allocation else None,
        "allocation_total_is_complete": False,
        "missing_information": missing,
        "explanation": explanation,
    }


def _normalize_employee_code(value: str | None) -> str | None:
    code = re.sub(r"\s+", "-", (value or "").strip()).upper()
    return code if _EMPLOYEE_ID_RE.fullmatch(code) else None


def _access_review_evidence(
    chunks: list[RetrievedChunk],
) -> tuple[str, RetrievedChunk] | None:
    """A policy sentence that triggers access review for employee changes."""
    best: tuple[int, str, RetrievedChunk] | None = None
    for chunk in chunks:
        metadata = chunk.metadata or {}
        title = " ".join((
            str(metadata.get("document_title") or metadata.get("title") or ""),
            chunk.filename or "",
        )).lower()
        for sentence in _sentences(chunk.text or ""):
            lowered = sentence.lower()
            if "access" not in lowered or "vendor" in lowered:
                continue
            if not _ACCESS_REVIEW_TRIGGER_RE.search(sentence):
                continue
            if not re.search(r"\b(?:review\w*|grant\w*|remov\w*|confirm\w*|chang\w*)\b", lowered):
                continue
            score = 0
            if re.search(r"\breview\w*", lowered):
                score += 2
            if re.search(r"\b(?:role|designation|responsibilit|reporting)\w*\b", lowered):
                score += 2
            if re.search(r"\bproject\b", lowered):
                score += 1
            if "security" in title or "access" in title:
                score += 1
            if best is None or score > best[0]:
                best = (score, sentence, chunk)
    return (best[1], best[2]) if best else None


def _reporting_line_impacts(
    scenario_text: str,
    chunks: list[RetrievedChunk],
    change_terms: set[str],
    conflict_sources: set[str],
) -> tuple[list[dict], set[str]]:
    """Ground a reporting-line move in the records that describe it.

    The scenario states the proposed relationship; the records can only
    establish the existing one. The employee and the current manager are
    therefore confirmed from a matching record, while the proposed manager and
    the project allocation remain unverified unless a record says the change
    reaches them. No cost, date, or relationship is inferred.
    """
    match = _REPORTING_LINE_SCENARIO_RE.search(scenario_text or "")
    if not match:
        return [], set()
    employee = _normalize_employee_code(match.group("employee"))
    current = _normalize_employee_code(match.group("current"))
    proposed = _normalize_employee_code(match.group("proposed"))
    if not employee or not current or not proposed or len({employee, current, proposed}) < 3:
        return [], set()

    def _records_for(code: str) -> list[RetrievedChunk]:
        return [
            chunk for chunk in chunks
            if _record_identity_matches_scenario(chunk, code)
        ]

    employee_records = _records_for(employee)
    if not employee_records:
        return [], set()
    directory = next(
        (chunk for chunk in employee_records if _PERSON_NAME_LINE_RE.search(chunk.text or "")),
        None,
    )
    allocation = next(
        (
            chunk for chunk in employee_records
            if _record_field_value(chunk.text or "", "Reporting Manager")
        ),
        None,
    )
    recorded_manager = (
        _normalize_employee_code(
            _record_field_value(allocation.text or "", "Reporting Manager")
        )
        if allocation is not None else None
    )
    existing_verified = bool(recorded_manager and recorded_manager == current)

    impacts: list[dict] = []
    consumed = {employee.lower(), current.lower(), proposed.lower()}

    employee_chunk = directory or allocation or employee_records[0]
    employee_name = None
    if directory is not None:
        name_match = _PERSON_NAME_LINE_RE.search(directory.text or "")
        employee_name = name_match.group(1).strip() if name_match else None
    identity = f"{employee} ({employee_name})" if employee_name else employee
    impacts.append(_impact_entry(
        "", employee, "employee", "confirmed", "high" if directory else "medium",
        "the employee directory/allocation record identifies this employee; the "
        "proposed change moves their reporting line",
        f"The retrieved record identifies {identity}, so the proposed reporting-line "
        "change directly affects this employee.",
        employee_chunk, change_terms, conflict_sources,
        evidence_text=_clip(employee_chunk.text or "") if employee_chunk else None,
    ))
    impacts[-1]["relationship_supported"] = True
    impacts[-1]["link_basis"] = "reporting_subject"

    if existing_verified and allocation is not None:
        impacts.append(_impact_entry(
            "", current, "employee", "confirmed", "high",
            f"the allocation record for {employee} lists {current} as reporting manager",
            f"The active allocation record for {employee} lists {current} as the "
            "reporting manager. The proposed move ends that documented direct-report "
            f"relationship, so {current}'s management responsibilities change.",
            allocation, change_terms, conflict_sources,
            evidence_text=_clip(allocation.text or ""),
        ))
        impacts[-1]["relationship_supported"] = True
        impacts[-1]["link_basis"] = "reporting_relationship"
    else:
        impacts.append(_impact_entry(
            "", current, "employee", "inferred", "low",
            "the scenario names this employee as the current manager, but no retrieved "
            "record documents the reporting relationship",
            f"The scenario names {current} as {employee}'s current reporting manager, "
            "but the retrieved records do not document that relationship; it must be "
            "confirmed before the management-responsibility change is treated as established.",
            allocation, change_terms, conflict_sources,
            evidence_text=_clip(allocation.text or "") if allocation else None,
        ))
        impacts[-1]["relationship_supported"] = False
        impacts[-1]["link_basis"] = "reporting_relationship_unverified"

    proposed_records = _records_for(proposed)
    proposed_chunk = proposed_records[0] if proposed_records else None
    proposed_name = None
    if proposed_chunk is not None:
        name_match = _PERSON_NAME_LINE_RE.search(proposed_chunk.text or "")
        proposed_name = name_match.group(1).strip() if name_match else None
    proposed_identity = f"{proposed} ({proposed_name})" if proposed_name else proposed
    impacts.append(_impact_entry(
        "", proposed, "employee", "inferred", "medium" if proposed_chunk else "low",
        "the scenario proposes this manager, but no record documents the relationship",
        f"The scenario proposes {proposed_identity} as {employee}'s new reporting "
        "manager. "
        + (
            "The directory confirms this employee exists, but no retrieved record places "
            f"them in a reporting relationship with {employee}; the proposed relationship "
            "is unverified."
            if proposed_chunk else
            "No retrieved record confirms this employee's existence or a reporting "
            f"relationship with {employee}; the proposed relationship is unverified."
        ),
        proposed_chunk, change_terms, conflict_sources,
        evidence_text=_clip(proposed_chunk.text or "") if proposed_chunk else None,
    ))
    impacts[-1]["relationship_supported"] = False
    impacts[-1]["link_basis"] = "reporting_proposed"

    if allocation is not None:
        project = _record_field_value(
            allocation.text or "", "Project Name", "Assigned Project", "Project"
        )
        if project:
            role = _record_field_value(allocation.text or "", "Project Role", "Role")
            percentage = _ALLOCATION_FIELD_RE.search(allocation.text or "")
            details = " ".join(
                part for part in (
                    f"as {role}" if role else "",
                    f"at {percentage.group(1)}% allocation" if percentage else "",
                ) if part
            )
            impacts.append(_impact_entry(
                "", project, "project", "inferred", "medium",
                f"the allocation record places {employee} on this project",
                f"The active allocation record for {employee} places them on {project}"
                + (f" {details}" if details else "")
                + ". No retrieved record states that the proposed reporting change alters "
                "this allocation, so the project dependency is existing context and its "
                "impact is unverified.",
                allocation, change_terms, conflict_sources,
                evidence_text=_clip(allocation.text or ""),
                related_to=employee,
            ))
            impacts[-1]["relationship_supported"] = False
            impacts[-1]["link_basis"] = "allocation_dependency"
            consumed.add(project.lower())

    access = _access_review_evidence(chunks)
    if access is not None:
        sentence, access_chunk = access
        source_name = _source_basename(access_chunk.filename or "The retrieved policy")
        impacts.append(_impact_entry(
            "", f"Access-control review for {employee}", "policy", "inferred", "medium",
            "the policy triggers an access review when role, project, or responsibilities change",
            f"{source_name} requires access review when an employee's role, project, "
            "designation, or responsibilities change. The proposed reporting change may "
            f"trigger that review for {employee}, but no retrieved record states which "
            "permissions change or who must approve them.",
            access_chunk, change_terms & _content_terms([sentence]), conflict_sources,
            evidence_text=sentence, preserve_evidence_text=True, related_to=employee,
        ))
        impacts[-1]["relationship_supported"] = False
        impacts[-1]["link_basis"] = "access_policy_trigger"
        impacts[-1]["item_category"] = "access_control"

    return impacts, consumed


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
    focus: str | None = None,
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
                result = _clip(joined[best_start:best_start + EVIDENCE_SNIPPET_CHARS])
            else:
                result = _clip(joined)
        else:
            result = _clip(text)
    else:
        result = _clip(text)
    if focus:
        # A combined table chunk can lead with another entity's rows. Prefer a
        # window that contains the entity this impact is about.
        focus_re = re.compile(rf"\b{re.escape(focus)}\b", re.IGNORECASE)
        if not focus_re.search(result):
            match = focus_re.search(text)
            if match:
                start = max(0, match.start() - 80)
                prefix = text[: match.start()]
                heading = max(prefix.rfind("### "), prefix.rfind("## "))
                if heading >= 0 and heading >= match.start() - 160:
                    start = heading
                result = _clip(text[start:start + EVIDENCE_SNIPPET_CHARS])
    return result


def _confidence_for(status: str, link_count: int, chunk: RetrievedChunk | None) -> tuple[str, str]:
    if status == "confirmed":
        if chunk is not None and is_record_engine_chunk(chunk):
            return "high", "the structured record states the item's change-relevant relationship"
        if link_count >= 2:
            return "high", "the retrieved record states how the item relates to the change"
        return "medium", "the retrieved record identifies the item and its change context"
    if status == "inferred":
        if chunk is not None and is_record_engine_chunk(chunk):
            return "medium", "the structured record names the item without documenting the change relationship"
        return "low", "the record names the item but does not establish how the change affects it"
    if status == "unresolved":
        return "low", "evidence is missing, ambiguous, or contradictory"
    if status == "potential":
        return "low", "possible consequence only; source evidence does not establish it"
    return "low", "evidence is missing, ambiguous, or contradictory"


# ── Evidence relevance helpers ──────────────────────────────────────────────
#
# Risk factors are only raised from a statement that names a risk dimension
# (cost, deadline) *and* belongs to the proposed change. A document is never
# treated as evidence of a risk merely because a matching word occurs in it.

_FINANCE_TERM_RE = re.compile(
    r"\b(?:costs?|budgets?|penalt(?:y|ies)|fees?|compensation|salar(?:y|ies)|"
    r"pric(?:e|es|ing)|invoices?|payroll|payments?)\b",
    re.IGNORECASE,
)
_AMOUNT_RE = re.compile(
    r"(?:[$£€]\s?\d|\b\d{1,3}(?:,\d{3})+\b|\b\d+\s?(?:k|thousand|million)\b)",
    re.IGNORECASE,
)
# Money attached to a different compensation regime does not price an ordinary
# leave entitlement. A deployment differential, for example, answers a
# different question from an annual-leave accrual change, so the sentence is out
# of scope unless the scenario itself concerns that regime.
_COMPENSATION_REGIME_RE = re.compile(
    r"\bmilitary\b|\breservist\w*\b|\bactive\s+duty\b|"
    r"\bactive\s+deployments?\b|\bdifferential\s+pay\b|\bsalary\s+gap\b|"
    r"\bcombat\s+pay\b|\bveteran\w*\b|\bnational\s+guard\b|\buserra\b",
    re.IGNORECASE,
)
# A sentence about a different compensation regime still counts when it
# explicitly states the change's effect on money ("the annual-leave change
# increases the salary gap ...").
_FINANCE_CHANGE_CUE_RE = re.compile(
    r"\b(?:proposed|this|the|a|an|leave[- ]policy|policy)\s+change\b|"
    r"\bchange[sd]?\s+(?:to|in|from)\b|"
    r"\b(?:increase[sd]?|decrease[sd]?|reduce[sd]?|raise[sd]?|cut)\b",
    re.IGNORECASE,
)
# Calendar nouns are shared by nearly every leave sentence; on their own they
# must not satisfy the two-term overlap that links money to the change.
_GENERIC_CHANGE_TERMS = {
    "day", "week", "month", "year", "calendar", "date", "period",
    "time", "effect", "tak",
}
# Change-management vocabulary recurs in generic guidance ("a proposed change
# should be recorded ..."). It describes change analysis, not the change under
# assessment, so it cannot carry evidence on its own.
_CHANGE_DISCOURSE_TERMS = _content_terms([
    "change", "changes", "changed", "propose", "proposed", "proposal",
    "affect", "affected", "impact", "impacts", "review", "record", "recorded",
    "update", "updated", "revision", "revised", "guidance",
])
# Role and field nouns appear in unrelated process records ("Reporting Manager"
# column, "project" coverage, "policy" guidance). Alone they cannot show that
# a sentence concerns the change rather than a different workflow.
_WEAK_SUBJECT_TERMS = _content_terms([
    "report", "reporting", "manager", "team", "member", "role", "project",
    "policy", "policies", "process", "system",
])
# A definite reference to the change event ("this change", "the proposed
# change", "the reporting-structure change"). A generic clause that merely
# reuses the change's subject phrase ("a promotion may result in changes to
# ... reporting structure") describes another process, not this change.
_CHANGE_REFERENCE_RE = re.compile(
    r"\b(?:this|the|proposed|planned|proposal|intended|pending)\s+"
    r"(?:[a-z][a-z-]*\s+){0,4}change\b",
    re.IGNORECASE,
)


def _named_entity_terms(text: str) -> set[str]:
    """Stemmed terms of the proper names in a scenario ("Project Orion").

    A source that names the same record or project is about the same subject,
    but the name alone does not connect the source to what the change does.
    """
    return _content_terms(_heuristic_entities(text or ""))


_HARD_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*,?\s+\d{4})\b",
    re.IGNORECASE,
)
_DEADLINE_CUE_RE = re.compile(
    r"\b(?:deadline|due\s+date|due\s+by|no\s+later\s+than|go-live|cutover|"
    r"expir(?:es|y|ation)|end\s+date|terminat(?:es|ion)\s+on|"
    r"must\s+(?:be\s+)?(?:completed|delivered|finished|migrated|live)\s+by|"
    r"effective\s+(?:on|from))\b",
    re.IGNORECASE,
)
_DEADLINE_MENTION_RE = re.compile(
    r"\b(?:deadline|milestone|due\s+date|go-live|cutover|notice\s+period|"
    r"end\s+date|expir(?:es|y)|schedule)\b",
    re.IGNORECASE,
)


def _change_linked_finance_evidence(
    chunks: list[RetrievedChunk],
    change_terms: set[str],
    scenario_text: str = "",
    subject_terms: set[str] | None = None,
    named_terms: set[str] | None = None,
) -> dict | None:
    """A sentence that names a financial dimension and belongs to the change.

    Two of the change's own terms must occur in the same sentence, at least one
    of them substantive, so a compensation clause in a document that only shares
    a calendar word with the scenario cannot create financial risk. The sentence
    must also share a substantive term with the change itself: a portfolio
    total that shares only the project name prices the portfolio, not this
    change. A sentence about military pay, deployment differentials, or salary
    gaps is excluded unless the scenario itself concerns that regime: it prices
    a different commitment, not the leave entitlement being changed.
    """
    subject_terms = subject_terms if subject_terms is not None else change_terms
    named_terms = named_terms or set()
    distinctive_named = named_terms - _WEAK_SUBJECT_TERMS - _GENERIC_CHANGE_TERMS
    for chunk in chunks:
        for sentence in _sentences(chunk.text or ""):
            if not _FINANCE_TERM_RE.search(sentence):
                continue
            if (
                _COMPENSATION_REGIME_RE.search(sentence)
                and not _COMPENSATION_REGIME_RE.search(scenario_text or "")
                and not _FINANCE_CHANGE_CUE_RE.search(sentence)
            ):
                continue
            sentence_terms = _content_terms([sentence])
            overlap = change_terms & sentence_terms
            if len(overlap) < 2 or not (overlap - _GENERIC_CHANGE_TERMS):
                continue
            subject_overlap = (
                (subject_terms & sentence_terms)
                - _GENERIC_CHANGE_TERMS
                - _CHANGE_DISCOURSE_TERMS
            )
            # The sentence must carry more than one of the change's own terms,
            # and at least one of them must be substantive: a portfolio total
            # that shares only "project Orion", or a parser description that
            # shares only "structured", says nothing about this change.
            if len(subject_overlap) < 2 or not (
                subject_overlap - _WEAK_SUBJECT_TERMS - named_terms
            ):
                continue
            # When the scenario names a record ("Project Orion"), a financial
            # clause must name it or refer to the change event itself. Generic
            # policy prose that reuses "reporting structure" is not a
            # consequence of this change even though it says "compensation".
            if (
                distinctive_named
                and not (distinctive_named & sentence_terms)
                and not _CHANGE_REFERENCE_RE.search(sentence)
            ):
                continue
            return {
                "chunk": chunk,
                "sentence": _clip(sentence),
                "terms": overlap,
                "amount": bool(_AMOUNT_RE.search(sentence)),
            }
    return None


_TRANSITION_TERM_RE = re.compile(
    r"\b(?:migrat(?:e|es|ed|ing|ion)|cutover|cut-over|transition(?:s|ed|ing)?|"
    r"handover|hand-over|knowledge\s+transfer|rollback|roll\s+back|"
    r"decommission\w*|parallel\s+run|backfill\w*)\b",
    re.IGNORECASE,
)

# Guidance about how to analyse a change ("when evaluating a hypothetical
# change ... compare ... transition handling") mentions transition terms
# without stating that a transition step belongs to this change. Treating that
# wording as evidence would assess dependency risk from advice, not facts.
_ADVISORY_TRANSITION_RE = re.compile(
    r"\bhypothetical\b|\billustrative\b|\bfor\s+example\b|\be\.g\.\b|"
    r"^\s*(?:when|whenever|if|before|after|once|where)\b[\s\S]*?"
    r"\b(?:compar(?:e|ing)|consider|ensure|review|check|trace|identify|"
    r"evaluate|assess|document|verify)\b|"
    r"^\s*(?:compare|consider|ensure|review|check|trace|identify|evaluate|"
    r"assess|document|verify)\b|"
    r"\bshould\s+(?:consider|compare|review|assess|evaluate|verify)\b|"
    r"\b(?:recommend|recommended|recommendation)\b|\bmay\s+want\s+to\b",
    re.IGNORECASE,
)


def _change_linked_transition_evidence(
    chunks: list[RetrievedChunk],
    change_terms: set[str],
) -> dict | None:
    """A transition step that is explicitly part of the proposed change.

    An integration impact proves that interfaces exist; it does not prove that
    a migration, handover, or rollback step belongs to this change. The
    sentence must share at least two of the change's own terms so a generic
    mention of "migration" elsewhere cannot assess transition risk.
    """
    for chunk in chunks:
        for sentence in _sentences(chunk.text or ""):
            if not _TRANSITION_TERM_RE.search(sentence):
                continue
            if _ADVISORY_TRANSITION_RE.search(sentence):
                continue
            overlap = change_terms & _content_terms([sentence])
            if len(overlap) < 2:
                continue
            return {
                "chunk": chunk,
                "sentence": _clip(sentence),
                "terms": overlap,
            }
    return None


def _deadline_commitment_evidence(
    chunks: list[RetrievedChunk],
    change_terms: set[str],
    scenario_text: str,
    is_person_reassignment: bool,
    subject_terms: set[str] | None = None,
    named_terms: set[str] | None = None,
) -> dict | None:
    """A dated commitment that is explicitly part of the proposed change.

    A bare date, an allocation end date, or an advisory mention of "project
    milestones" is schedule context, not a deadline of this change. An
    allocation end date only counts when the scenario names that exact
    employee record. Dates recorded on a source that shares only the project
    name (an allocation row's start/end dates) are not a deadline for the
    change itself.
    """
    subject_terms = subject_terms if subject_terms is not None else change_terms
    named_terms = named_terms or set()
    distinctive_named = named_terms - _WEAK_SUBJECT_TERMS - _GENERIC_CHANGE_TERMS
    for chunk in chunks:
        for sentence in _sentences(chunk.text or ""):
            if not (_HARD_DATE_RE.search(sentence) and _DEADLINE_CUE_RE.search(sentence)):
                continue
            sentence_terms = _content_terms([sentence])
            overlap = change_terms & sentence_terms
            if len(overlap) < 2:
                continue
            subject_overlap = (
                (subject_terms & sentence_terms)
                - _GENERIC_CHANGE_TERMS
                - _CHANGE_DISCOURSE_TERMS
            )
            # The sentence must carry more than one of the change's own terms,
            # and at least one of them must be substantive: a portfolio total
            # that shares only "project Orion", or a parser description that
            # shares only "structured", says nothing about this change.
            if len(subject_overlap) < 2 or not (
                subject_overlap - _WEAK_SUBJECT_TERMS - named_terms
            ):
                continue
            # A date on a generic clause that merely reuses "reporting
            # structure" is schedule context, not a commitment of this change.
            if (
                distinctive_named
                and not (distinctive_named & sentence_terms)
                and not _CHANGE_REFERENCE_RE.search(sentence)
            ):
                continue
            return {
                "chunk": chunk,
                "sentence": _clip(sentence),
                "terms": overlap,
                "basis": "dated_commitment",
            }
    if is_person_reassignment:
        for chunk in chunks:
            if not _record_identity_matches_scenario(chunk, scenario_text):
                continue
            end_date = _record_field_value(chunk.text or "", "Allocation End", "End Date")
            if end_date:
                return {
                    "chunk": chunk,
                    "sentence": _clip(chunk.text or ""),
                    "terms": change_terms,
                    "basis": "matched_allocation_end",
                    "date": end_date,
                }
    return None


def _chunks_mention_deadlines(chunks: list[RetrievedChunk]) -> bool:
    return any(
        _HARD_DATE_RE.search(chunk.text or "") or _DEADLINE_MENTION_RE.search(chunk.text or "")
        for chunk in chunks
    )


_WORKFLOW_NAME_RE = re.compile(
    r"((?:[A-Z][A-Za-z0-9&/’'\-]+|[A-Z]{2,})"
    r"(?:\s+(?:and|&|of|for|the|a|to|[A-Za-z0-9&/’'\-]+)){0,7}?"
    r"\s+(?:[Ww]orkflow|[Pp]rocess|[Pp]rocedure))\b"
)
_WORKFLOW_NON_HEADING_RE = re.compile(
    r"\b(?:should|must|will|can|may|would|could|trace|use|using|follow|review|"
    r"ensure|requires?|provides?|needs?)\b",
    re.IGNORECASE,
)
_WORKFLOW_ACTION_RE = re.compile(
    r"\b(?:submits?|submitted|reviews?|reviewed|approv(?:e|es|ed|al|als)|"
    r"rejects?|rejected|updates?|updated|records?|recorded|"
    r"notif(?:y|ies|ied|ication)|escalat(?:e|es|ed|ion)|routes?|routed|"
    r"requests?|requested|workflow)\b",
    re.IGNORECASE,
)


def _documented_workflow(
    chunk: RetrievedChunk,
    change_terms: set[str],
) -> dict | None:
    """A named operating workflow in the chunk that the change itself targets.

    The workflow name must be heading-like and share the change's own terms;
    the describing sentence must also share a change term and name an operating
    step. A single shared term is enough when that term is the document's own
    subject (the "Leave" in a leave policy), because a run-on extraction can
    prefix the numbered heading with the page's running header. The result is
    the current process, so callers record it as inferred until evidence states
    how the change alters a step.
    """
    text = chunk.text or ""
    if not text:
        return None
    document_label = " ".join((
        chunk.filename or "",
        chunk.document_title or "",
        str((chunk.metadata or {}).get("document_title") or ""),
    ))
    document_terms = _content_terms([document_label])
    generic_subject_terms = {"polic", "process", "workflow", "procedur", "system", "document"}
    best_name: tuple[tuple[int, int], str, set[str]] | None = None
    for sentence in _sentences(text):
        # A run-on extraction can place the section heading after the running
        # header ("... Policy — continued 9. Leave request and approval
        # workflow"). Drop that prefix only when a numbered heading follows;
        # an unnumbered prose clause is still rejected by the start check.
        heading = sentence.strip()
        numbered = re.search(r"(?:^|\s)(\d{1,2}[.)])\s+\S", heading)
        if numbered and numbered.start() > 0:
            prefix = heading[: numbered.start()].strip()
            if _RUNNING_HEADER_RE.search(prefix) or len(prefix.split()) <= 12:
                heading = heading[numbered.start():].strip()
        # Only a heading-like name counts. A prose clause such as "references
        # in the HR Employee Handbook and any employee-facing process guides"
        # is not the name of a workflow, so the match must open the sentence
        # (after any markdown or section-number prefix).
        heading = re.sub(r"^\s*(?:[#*>\-]+\s*|\d{1,2}[.)]\s*)+", "", heading)
        for match in _WORKFLOW_NAME_RE.finditer(heading):
            if match.start() != 0:
                break
            name = re.sub(r"\s+", " ", match.group(1)).strip(" .,:;-")
            words = name.split()
            if len(words) < 2 or len(words) > 8 or not words[0][:1].isupper():
                continue
            if _WORKFLOW_NON_HEADING_RE.search(name):
                continue
            overlap = _content_terms([name]) & change_terms
            if len(overlap) < 2:
                # A single shared term is only accepted when it is the
                # document's own subject, not a generic process word.
                subject_overlap = (overlap - generic_subject_terms) & document_terms
                if len(overlap) != 1 or not subject_overlap:
                    continue
            rank = (len(overlap), -match.start())
            if best_name is None or rank > best_name[0]:
                best_name = (rank, name, overlap)
    if best_name is None:
        return None
    _, name, name_terms = best_name
    best_sentence: tuple[int, str, set[str]] | None = None
    for sentence in _sentences(text):
        if not _WORKFLOW_ACTION_RE.search(sentence):
            continue
        overlap = change_terms & _content_terms([sentence])
        # The name already ties the workflow to the change. An operating step
        # sentence that repeats the workflow's own subject ("... the leave
        # system updates the balance") is sufficient when the name was
        # accepted on a single subject term.
        if len(overlap) < 2:
            name_overlap = _content_terms([sentence]) & name_terms
            if not name_overlap:
                continue
        if best_sentence is None or (
            len(overlap), len(_content_terms([sentence]) & name_terms)
        ) > (
            best_sentence[0], len(_content_terms([best_sentence[1]]) & name_terms)
        ):
            best_sentence = (len(overlap), sentence, overlap)
    if best_sentence is None:
        return None
    _, sentence, sentence_terms = best_sentence
    return {
        "name": name,
        "sentence": sentence,
        "keywords": name_terms,
        "terms": sentence_terms | name_terms,
    }


# ── Downstream dependency extraction ────────────────────────────────────────
#
# A policy revision usually names its own downstream dependants ("can affect
# HR system rules, employee balances, manager approvals ..."). Those items are
# derived from the retrieved sentence, not from a list of expected entities:
# the cue span and the sentence's own dependency wording decide what is
# reported, its status, and the evidence it cites.

_DOWNSTREAM_IMPACT_CUE_RE = re.compile(
    r"\b(?:can|may|could|might|will|would)\s+(?:also\s+)?(?:affect|impact|require|change)\b"
    r"|\b(?:potential|likely|possible|downstream|related|resulting)\s+impacts?\b"
    r"|\bimpacts?\s+(?:include|includes|may\s+include|can\s+include)\b",
    re.IGNORECASE,
)
_DOWNSTREAM_OBLIGATION_RE = re.compile(
    r"\b(?:should|must|will|required?|needs?\s+to|has\s+to|have\s+to)\b",
    re.IGNORECASE,
)
_DOWNSTREAM_MECHANISM_RE = re.compile(
    r"\b(?:recorded|records?|maintained|maintains?|stored|tracked|configured|"
    r"calculated|recalculated|updated|updates?|captures?|captured|"
    r"approve[sd]?|publish(?:ed|ing)?|notif(?:y|ies|ied)|coordinate[sd]?)\b",
    re.IGNORECASE,
)
_DOWNSTREAM_ITEM_SPLIT_RE = re.compile(
    r"\s*(?:,|;|\band\b|\bor\b)\s*",
    re.IGNORECASE,
)
_DOWNSTREAM_ITEM_DROP_RE = re.compile(
    r"^(?:the|a|an|and|or|also|other|such|its|their|these|those|this|that)\s+",
    re.IGNORECASE,
)

# Generic dependency categories. Each rule maps the source's own wording to a
# stable label so the same dependency named in several sections is reported
# once. The rules are domain vocabulary (where a rule change can propagate),
# not a list of answers for a particular scenario.
_DOWNSTREAM_CATEGORY_RULES: tuple[
    tuple[str, str, str, re.Pattern[str]], ...
] = (
    (
        "hr_system",
        "HR system configuration",
        "system",
        re.compile(
            r"\b(?:hr|human[- ]resources?|leave|time[- ]off|payroll)\s*"
            r"(?:\w+\s+){0,2}(?:system|platform)\b"
            r"|\bsystem\s+configuration\b|\bleave[- ]system\b",
            re.IGNORECASE,
        ),
    ),
    (
        "balances",
        "Employee leave balances",
        "business_entity",
        re.compile(r"\bbalances?\b|\bcarry[- ]?forward\b", re.IGNORECASE),
    ),
    (
        "handbook",
        "HR handbook references",
        "document",
        re.compile(r"\bhandbook\b", re.IGNORECASE),
    ),
    (
        "manager_guidance",
        "Manager approval guidance",
        "document",
        re.compile(
            r"\bmanagers?\b[^.;]{0,60}\b(?:guidance|approvals?|approve[sd]?|reviews?|reviewed)\b"
            r"|\bmanager\s+guidance\b",
            re.IGNORECASE,
        ),
    ),
    (
        "project_coverage",
        "Project staffing and coverage",
        "project",
        re.compile(
            r"\b(?:project|staffing|critical)\s+(?:coverage|plans?|staffing)\b"
            r"|\bcoverage\b[^.;]{0,80}\b(?:project|critical|staff)\b"
            r"|\b(?:project|critical)\b[^.;]{0,80}\bcoverage\b",
            re.IGNORECASE,
        ),
    ),
    (
        "communication",
        "Employee communication",
        "procedure",
        re.compile(
            # A communication only matters when it is tied to the change or
            # its audience; "same-day notification protocols" in an unrelated
            # operational section is not evidence of change communication.
            r"\b(?:employee|staff|affected|manager)[- ](?:facing\s+)?communications?\b"
            r"|\bcommunications?\b[^.;]{0,80}\b(?:change|polic\w*|effective|publish\w*|approv\w*|leave)\b"
            r"|\b(?:change|polic\w*|effective|publish\w*|approv\w*|leave)\b[^.;]{0,80}\bcommunications?\b"
            r"|\bnotif(?:y|ies|ied|ication|ications)\b[^.;]{0,40}"
            r"\b(?:employees?|staff|managers?|affected|change|polic\w*)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "policy_text",
        "Policy wording and effective date",
        "policy",
        re.compile(r"\bwording\b|\beffective\s+date\b", re.IGNORECASE),
    ),
)


# A sentence may lend its clauses the change context only when it actually
# talks about a change or revision. "Casual leave is up to eight days per
# year; employees should notify their manager" shares the word "leave" but is
# ordinary policy prose, not a statement about the proposed change.
_DOWNSTREAM_CHANGE_CONTEXT_RE = re.compile(
    r"\b(?:propos\w*|publish\w*|introduc\w*|chang(?:e|es|ed|ing)|"
    r"updat(?:e|es|ed|ing)|revis(?:e|es|ed|ing)|amend\w*|modif\w*|"
    r"transition\w*)\b",
    re.IGNORECASE,
)

# A workflow description ("the manager approves the request", "HR updates the
# balance") proves the process exists; it does not prove the proposed change
# alters it. Confirmation therefore needs an explicit reference to the change
# itself, its publication, or its effective date.
_DOWNSTREAM_CHANGE_REFERENCE_RE = re.compile(
    r"\b(?:proposed|this|the|a|an|leave[- ]policy|policy)\s+change\b|"
    r"\bchange[sd]?\s+(?:to|in|from)\b|"
    r"\b(?:before|after|when)\s+publish\w*\b|"
    r"\bpublish\w*\s+(?:a\s+)?(?:leave[- ]policy\s+)?change\b|"
    r"\beffective\s+date\b|\brevis(?:ed|ion)\b|\bamend\w*\b|"
    r"\bnew\s+polic\w*\b|\bintroduc\w*\b",
    re.IGNORECASE,
)

# Telling a manager about a day off is ordinary operational prose, not
# communication of a policy change. Communication evidence must mention the
# change, its publication, or its effective date.
_COMMUNICATION_CHANGE_CONTEXT_RE = re.compile(
    r"\bpublish\w*\b|\bpolicy[- ]change\w*\b|\bchange[sd]?\s+(?:to|in)\b|"
    r"\beffective\s+date\b|"
    r"\bnotif\w*\b[^.;]{0,60}\b(?:change|polic\w*|effective)\b|"
    r"\b(?:change|polic\w*|effective)\b[^.;]{0,60}\bnotif\w*\b|"
    r"\bcommunicat\w*\b[^.;]{0,60}\b(?:change|polic\w*|effective)\b|"
    r"\b(?:change|polic\w*|effective)\b[^.;]{0,60}\bcommunicat\w*\b",
    re.IGNORECASE,
)


def _downstream_category_for_text(text: str) -> tuple[str, str, str] | None:
    """First dependency category whose vocabulary the text uses."""
    for category, label, impact_type, pattern in _DOWNSTREAM_CATEGORY_RULES:
        if pattern.search(text or ""):
            return category, label, impact_type
    return None


def _downstream_category_for_label(label: str) -> str | None:
    for category, _label, _impact_type, pattern in _DOWNSTREAM_CATEGORY_RULES:
        if pattern.search(label or ""):
            return category
    return None


def _split_downstream_items(span: str) -> list[str]:
    """Short noun phrases from the cue's enumerated impact list."""
    span = re.sub(r"^\s*(?:include[sd]?|are|is|:)\s*", "", span or "", flags=re.IGNORECASE)
    span = span.strip().rstrip(".")
    items: list[str] = []
    for part in _DOWNSTREAM_ITEM_SPLIT_RE.split(span):
        candidate = _DOWNSTREAM_ITEM_DROP_RE.sub("", part.strip(" .,:;-"))
        candidate = re.sub(r"\s+", " ", candidate).strip()
        if len(candidate) < 3:
            continue
        words = candidate.split()
        if len(words) > 7:
            continue
        if all(
            len(_WORD_RE.findall(word.lower())[0]) <= 2
            if _WORD_RE.findall(word.lower()) else True
            for word in words
        ):
            continue
        items.append(candidate)
    return list(dict.fromkeys(items))


def _downstream_cue_status(sentence: str) -> str:
    if re.search(
        r"\b(?:potential|likely|possible)\s+impacts?\b"
        r"|\bimpacts?\s+(?:include|includes|may\s+include|can\s+include)\b",
        sentence,
        re.IGNORECASE,
    ):
        return "potential"
    if re.search(
        r"\bwill\s+(?:also\s+)?(?:affect|impact|require|change)\b",
        sentence,
        re.IGNORECASE,
    ):
        return "confirmed"
    return "inferred"


# Workforce vocabulary describes the subject of a policy change, not the change
# itself. "employment requirements" and "employee communications" share a stem
# with every scenario that mentions employees, so they cannot anchor a sentence
# to this particular change.
_GENERIC_SUBJECT_STEMS = frozenset(
    _stem(term) for term in _GENERIC_ENTITY_TERMS
) | {_stem("employment"), _stem("workforce"), _stem("personnel")}

_DETERMINER_TOKENS = frozenset(
    {
        "a", "an", "the", "this", "that", "these", "those", "its", "their",
        "our", "your", "his", "her", "its", "any", "some", "all", "each",
        "every", "no", "both", "either", "neither", "another", "such",
    }
)

# Timing and status words qualify how much of a subject exists, not which
# category it belongs to: "future leave" and "existing balances" are still the
# scenario's own subject.
_NON_CATEGORY_QUALIFIERS = frozenset(
    {
        "future", "existing", "approved", "final", "previous", "prior",
        "upcoming", "planned", "already", "unused", "remaining", "outstanding",
        "recent", "next", "last", "same", "other", "different", "relevant",
        "applicable", "affected", "additional",
        # Verbs that introduce or enumerate a subject ("impacts include
        # leave-system configuration") are not category qualifiers.
        "include", "includes", "including", "cover", "covers", "involve",
        "involves", "require", "requires", "address", "addresses",
    }
)


def _word_before(text: str, start: int) -> str | None:
    """The content word immediately preceding a match, skipping determiners."""
    segment = re.split(r"[.;:,()\[\]\n]", (text or "")[:start])[-1]
    tokens = re.findall(r"[A-Za-z][A-Za-z'\u2019-]*", segment)
    while tokens and tokens[-1].lower() in _DETERMINER_TOKENS:
        tokens.pop()
    return tokens[-1].lower() if tokens else None


def _scenario_subject_words(scenario_text: str) -> tuple[set[str], set[str]]:
    """The scenario's own subject words and the qualifiers it uses with them.

    ``distinctive`` excludes generic change wording and workforce vocabulary, so
    "employees" or "change" alone cannot anchor a sentence. ``qualifiers``
    records the words the scenario itself puts in front of its subject ("annual"
    for "annual leave"); a different qualifier ("parental leave") marks a
    different subject.
    """
    scenario_text = scenario_text or ""
    distinctive = {
        word.lower()
        for word in _WORD_RE.findall(scenario_text)
        if len(word) > 2
        and word.lower() not in _STOPWORD_TERMS
        and word.lower() not in _GENERIC_CHANGE_TERMS
        and word.lower() not in _CHANGE_DISCOURSE_TERMS
        and word.lower() not in _WEAK_SUBJECT_TERMS
        and word.lower() not in _GENERIC_ENTITY_TERMS
        and _stem(word.lower()) not in _GENERIC_SUBJECT_STEMS
        and not word.isdigit()
    }
    qualifiers = set(distinctive)
    for match in re.finditer(r"[A-Za-z][A-Za-z'\u2019-]*", scenario_text):
        word = match.group(0).lower()
        if word not in distinctive:
            continue
        previous = _word_before(scenario_text, match.start())
        if (
            previous
            and previous not in _STOPWORD_TERMS
            and previous not in _GENERIC_ENTITY_TERMS
            and previous not in _CHANGE_DISCOURSE_TERMS
            and not previous.endswith(("ing", "ed"))
        ):
            qualifiers.add(previous)
    return distinctive, qualifiers


def _head_use_matches_scenario(
    sentence: str, head: str, qualifiers: set[str]
) -> bool:
    """Whether any use of ``head`` in the sentence belongs to the scenario."""
    pattern = re.compile(rf"\b{re.escape(head)}\b", re.IGNORECASE)
    seen = False
    for match in pattern.finditer(sentence or ""):
        seen = True
        previous = _word_before(sentence, match.start())
        if previous is None or previous.endswith(("ing", "ed")):
            return True
        if (
            previous in qualifiers
            or previous in _NON_CATEGORY_QUALIFIERS
            or previous in _STOPWORD_TERMS
            or previous in _GENERIC_ENTITY_TERMS
            or previous in _CHANGE_DISCOURSE_TERMS
            or previous in _GENERIC_CHANGE_TERMS
            or _stem(previous) in _GENERIC_SUBJECT_STEMS
            or any(
                len(candidate) >= 4 and previous.startswith(candidate)
                for candidate in qualifiers
            )
        ):
            return True
    return not seen


def _sentence_anchors_change_subject(sentence: str, scenario_text: str) -> bool:
    """False when the sentence's only shared subject is a different category.

    "Changes to parental leave ... require review of employee communications"
    shares the word "leave" with an annual-leave change but is about another
    category, so it cannot confirm a dependency of this change.
    """
    if not scenario_text:
        return True
    distinctive, qualifiers = _scenario_subject_words(scenario_text)
    if not distinctive:
        return True
    distinctive_stems = {_stem(word) for word in distinctive}
    heads = [
        word.lower()
        for word in _WORD_RE.findall(sentence or "")
        if _stem(word.lower()) in distinctive_stems
        and word.lower() not in _STOPWORD_TERMS
    ]
    if not heads:
        return False
    return any(
        _head_use_matches_scenario(sentence, head, qualifiers)
        for head in dict.fromkeys(heads)
    )


def _downstream_sentence_status(
    sentence: str,
    change_linked: bool = False,
    inherited_obligation: bool = False,
) -> str:
    """A mechanism/obligation is confirmed only when the sentence is about the change.

    Describing the current workflow is evidence that an item exists, not that
    the proposed change affects it; such a sentence stays inferred. A clause
    that is one item in a change-linked obligation list ("... should approve
    the wording; prepare communications; update the system") inherits the
    confirmation from the sentence that governs it.
    """
    if inherited_obligation:
        return "confirmed"
    if change_linked and (
        _DOWNSTREAM_MECHANISM_RE.search(sentence)
        or _DOWNSTREAM_OBLIGATION_RE.search(sentence)
    ):
        return "confirmed"
    return "inferred"


def _downstream_impact_records(
    chunks: list[RetrievedChunk],
    change_terms: set[str],
    subject_terms: set[str] | None = None,
    scenario_text: str = "",
) -> list[dict]:
    """Sentences that document a downstream dependency of the proposed change.

    Only a chunk that itself shares at least two of the change's own terms is
    scanned, and a sentence without an impact cue must share one of those terms
    either itself or with the full sentence its semicolon clause belongs to. A
    cue sentence that enumerates "potential impacts include ..." is accepted
    when the containing document is change-linked, because the cue itself
    establishes that the list belongs to this change.

    The sentence must also concern what the change actually does: generic
    guidance that mentions "a proposed change", or a source that only shares
    the project or record name, says nothing about this change and is skipped.
    """
    if not chunks or not change_terms:
        return []
    subject_terms = subject_terms if subject_terms is not None else change_terms
    named_terms = _named_entity_terms(scenario_text)
    # A section that documents a dependency ("balances should be recorded in
    # the HR system") may repeat only one of the change's terms even though the
    # surrounding document discusses the change throughout. Scope the document
    # once, then scan its sections.
    document_terms: dict[str, set[str]] = {}
    for chunk in chunks:
        key = chunk.filename or chunk.id
        document_terms.setdefault(key, set()).update(_chunk_terms(chunk))
    records: list[dict] = []
    for chunk in chunks:
        if _is_person_record(chunk) or _is_incident_record(chunk):
            continue
        text = chunk.text or ""
        if len(document_terms.get(chunk.filename or chunk.id, set()) & change_terms) < 2:
            continue
        # Semicolon clauses share the context of the full sentence that
        # introduces them: "Before publishing a leave-policy change ... prepare
        # employee and manager communications" is change-linked even though the
        # middle clause repeats none of the change's own terms.
        for full_sentence in _FULL_SENTENCE_SPLIT_RE.split(text):
            sentence_terms = _content_terms([full_sentence])
            subject_overlap = subject_terms & sentence_terms
            if not (
                subject_overlap
                - _GENERIC_CHANGE_TERMS
                - _CHANGE_DISCOURSE_TERMS
                - _WEAK_SUBJECT_TERMS
                - _GENERIC_SUBJECT_STEMS
                - named_terms
            ):
                continue
            if not _sentence_anchors_change_subject(full_sentence, scenario_text):
                # A shared word is not enough: "Changes to parental leave ..."
                # shares "leave" with an annual-leave change while describing a
                # different category, so it cannot document this change.
                continue
            context_terms = change_terms & sentence_terms
            inherits_context = bool(
                context_terms
                and _DOWNSTREAM_CHANGE_CONTEXT_RE.search(full_sentence)
            )
            change_linked = bool(
                _DOWNSTREAM_CHANGE_REFERENCE_RE.search(full_sentence)
            )
            full_obligation = bool(_DOWNSTREAM_OBLIGATION_RE.search(full_sentence))
            for sentence in _sentences(full_sentence):
                overlap = change_terms & _content_terms([sentence])
                cue = _DOWNSTREAM_IMPACT_CUE_RE.search(sentence)
                if not overlap and not cue and not inherits_context:
                    continue
                status = (
                    _downstream_cue_status(sentence) if cue
                    else _downstream_sentence_status(
                        sentence,
                        change_linked,
                        inherited_obligation=change_linked and full_obligation,
                    )
                )
                if (
                    not overlap and not cue and status == "confirmed"
                    and not (change_linked and full_obligation)
                ):
                    # The clause itself says nothing about the change; only the
                    # sentence around it does, so it cannot be confirmed alone
                    # unless that sentence imposes a change-related obligation.
                    status = "inferred"
                items: list[tuple[str, str]] = []
                if cue:
                    for raw in _split_downstream_items(sentence[cue.end():]):
                        category = _downstream_category_for_text(raw)
                        if category is not None:
                            items.append((category[1], category[0]))
                        elif len(overlap) >= 2 and len(_content_terms([raw])) >= 2:
                            # An unclassified list item is only credible when the
                            # sentence that introduces it is change-linked in its
                            # own right; otherwise any shared noun leaks through.
                            items.append((raw, "other"))
                for category, label, _impact_type, pattern in _DOWNSTREAM_CATEGORY_RULES:
                    if not pattern.search(sentence):
                        continue
                    if (
                        category == "communication"
                        and not _COMMUNICATION_CHANGE_CONTEXT_RE.search(full_sentence)
                    ):
                        continue
                    items.append((label, category))
                if not items:
                    continue
                # A semicolon clause is often the only part that names the
                # dependency ("... prepare employee and manager
                # communications"). Display the complete sentence it belongs to
                # so the report never shows a clause fragment as the evidence.
                complete_sentence = full_sentence.strip()
                fragment = bool(complete_sentence and sentence.strip() != complete_sentence)
                records.append({
                    "chunk": chunk,
                    "sentence": complete_sentence if fragment else sentence,
                    "clause": sentence,
                    "fragment": fragment,
                    "items": list(dict.fromkeys(items)),
                    "terms": overlap,
                    "status": status,
                })
    return records


_DOWNSTREAM_TYPE_BY_CATEGORY = {
    category: impact_type
    for category, _label, impact_type, _pattern in _DOWNSTREAM_CATEGORY_RULES
}
_DOWNSTREAM_STATUS_RANK = {"unresolved": 0, "potential": 1, "inferred": 2, "confirmed": 3}


def _downstream_impact_entries(
    records: list[dict],
    conflicts: list,
) -> list[dict]:
    """Best evidence per dependency label, across every retrieved section."""
    best: dict[str, dict] = {}
    for record in records:
        chunk = record["chunk"]
        # Cross-encoder scores are frequently negative; clamping them to zero
        # collapses every candidate into a tie and loses the ordering that
        # distinguishes a direct policy statement from incidental wording.
        if chunk.rerank_score is not None:
            rank_score = chunk.rerank_score
        elif chunk.rrf_score is not None:
            rank_score = chunk.rrf_score
        else:
            # A record with no ranking information must not outrank one that
            # was scored: cross-encoder scores are often negative, so filling
            # in 0.0 would silently promote unranked chunks above better ones.
            rank_score = float("-inf")
        for label, category in record["items"]:
            key = label.lower()
            candidate = {
                "label": label,
                "category": category,
                "impact_type": _DOWNSTREAM_TYPE_BY_CATEGORY.get(category, "document"),
                "status": record["status"],
                "chunk": chunk,
                "sentence": record["sentence"],
                "clause": record.get("clause"),
                "fragment": record.get("fragment", False),
                "terms": record["terms"],
                "rank": rank_score,
            }
            existing = best.get(key)
            if existing is None or (
                _DOWNSTREAM_STATUS_RANK[candidate["status"]],
                candidate["rank"],
            ) > (
                _DOWNSTREAM_STATUS_RANK[existing["status"]],
                existing["rank"],
            ):
                best[key] = candidate
    entries = list(best.values())
    for entry in entries:
        # The authoritative entitlement value is the subject of any detected
        # conflict, so its policy wording cannot be treated as settled. Other
        # dependencies remain documented by their own sentence.
        if entry["category"] == "policy_text" and _conflict_topic_matches(
            _content_terms([entry["label"], entry["sentence"]]), conflicts
        ):
            entry["status"] = "unresolved"
    return entries


def _conflict_excerpt(statement: dict, topic_terms: set[str]) -> str:
    """The complete sentence/row of a participant that shows the disagreement."""
    complete = statement.get("conflict_sentence")
    if complete:
        return re.sub(r"\s+", " ", str(complete)).strip()
    excerpts = statement.get("excerpts") or []
    if excerpts:
        return re.sub(r"\s+", " ", str(excerpts[0])).strip()
    text = statement.get("evidence") or ""
    best: tuple[int, int, str] | None = None
    for index, sentence in enumerate(_sentences(text)):
        overlap = len(topic_terms & _content_terms([sentence]))
        numbers = len(re.findall(r"\b\d+(?:\.\d+)?\b", sentence))
        key = (overlap, numbers)
        if best is None or key > best[:2]:
            best = (overlap, numbers, sentence)
    return _clip(best[2] if best else text)


def _conflict_topic_key(
    conflict,
    concept: str | None = None,
    attribute: str | None = None,
) -> str:
    concept = concept or getattr(conflict, "concept", None)
    attribute = attribute or getattr(conflict, "attribute", None)
    if concept and attribute:
        return f"{concept}:{attribute}"
    topic = str(getattr(conflict, "topic", "") or "")
    slug = re.sub(r"[^a-z0-9]+", "_", topic.lower()).strip("_")
    return slug[:80] or "unclassified_conflict"


def _human_value(value) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value)


def _sortable_value(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, float(value), "")
    return (1, 0.0, str(value))


def _conflict_site(statement: dict) -> str | None:
    """Document plus page/section label for one participant, when recorded."""
    source = statement.get("source_file") or statement.get("source")
    location = statement.get("location")
    page = statement.get("page_number")
    section = statement.get("section")
    if not location and page is not None:
        location = f"Page {page}"
    if section and section not in str(location or ""):
        location = f"{location}, section {section}" if location else f"section {section}"
    if source and location:
        return f"{source}, {location}"
    return source or location


def _conflict_description(
    conflict_kind: str,
    statements: list[dict],
    conflicting_values: list[dict],
    concept_label: str | None,
    attribute_label: str | None,
) -> str:
    """Readable description built only from the stored excerpts and values.

    The detector's keyword topic (for example ``balance hr leave manager
    reporting request system``) is kept verbatim as the raw ``topic`` for export
    compatibility, but it is never the human-facing description. Values,
    documents and page/section references below are copied from the retrieved
    conflict participants; nothing is inferred or invented.
    """
    subject = " ".join(
        part for part in (concept_label, attribute_label) if part
    ).strip()
    same_document = conflict_kind == "same_document"
    prefix = (
        "This document states different values in separate sections"
        if same_document
        else "Retrieved sources state different values"
    )

    entries: dict[tuple[str, tuple], dict] = {}
    for item in conflicting_values or []:
        value = item.get("value")
        if value is None:
            continue
        unit_label = str(item.get("unit_label") or item.get("unit") or "").strip()
        key = (unit_label, _sortable_value(value))
        entry = entries.setdefault(key, {"label": _human_value(value), "sites": []})
        site = _conflict_site(item)
        if site and site not in entry["sites"]:
            entry["sites"].append(site)
    if entries:
        parts: list[str] = []
        for (unit_label, _key), entry in sorted(
            entries.items(), key=lambda item: (item[0][0], item[0][1])
        ):
            text = f"{entry['label']} {unit_label}".strip()
            if entry["sites"]:
                text += f" ({'; '.join(entry['sites'])})"
            parts.append(text)
        lead = f"{prefix} for {subject}" if subject else prefix
        return f"{lead}: {'; '.join(parts)}."

    quoted: list[str] = []
    for statement in statements:
        excerpt = re.sub(r"\s+", " ", str(statement.get("excerpt") or "")).strip()
        if not excerpt:
            continue
        if len(excerpt) > 240:
            excerpt = excerpt[:237].rstrip() + "…"
        site = _conflict_site(statement) or "An unidentified source"
        quoted.append(f'{site} states "{excerpt}"')
    if len(quoted) >= 2:
        lead = (
            "Sections of the same document make incompatible statements"
            if same_document
            else "Retrieved sources make incompatible statements"
        )
        return f"{lead}: {'; '.join(quoted)}."
    if quoted:
        return f"An incompatible statement was retrieved: {quoted[0]}."
    return (
        "Retrieved evidence contains conflicting statements, but no readable "
        "excerpt was stored for them."
    )


def _conflict_value_summary(conflicting_values: list[dict]) -> str | None:
    """Short '24 days, 25 days and 30 days' summary of the recorded values."""
    grouped: dict[str, dict[tuple, str]] = {}
    for item in conflicting_values or []:
        value = item.get("value")
        if value is None:
            continue
        unit_label = str(item.get("unit_label") or item.get("unit") or "").strip()
        grouped.setdefault(unit_label, {})[_sortable_value(value)] = _human_value(value)
    phrases: list[str] = []
    for unit_label in sorted(grouped):
        values = [grouped[unit_label][key] for key in sorted(grouped[unit_label])]
        if not values:
            continue
        joined = (
            values[0]
            if len(values) == 1
            else f"{', '.join(values[:-1])} and {values[-1]}"
        )
        phrases.append(f"{joined} {unit_label}".strip())
    return "; ".join(phrases) or None


def _conflict_subject(conflict: dict) -> str:
    """Readable subject for a conflict; never the detector's keyword topic."""
    label = str(conflict.get("label") or "").strip()
    if label:
        return label
    description = str(conflict.get("description") or "").strip().rstrip(".")
    if description:
        return description
    return "the conflicting records"


def _conflict_topics_with_evidence(
    conflicts: list,
    assessments: dict[str, dict] | None = None,
    authority_by_source: dict[str, dict] | None = None,
) -> list[dict]:
    """Conflict topics with each source's location and conflicting excerpt.

    Both sides stay separate: nothing is merged or preferred here, and the
    resolution is left to the document owner. Same-document conflicts keep the
    exact value, page, section and complete sentence for every section that
    disagrees; cross-source conflicts keep their original comparison.

    When authority assessments are supplied, each topic also reports the
    explicit authority class of every participant, the grouped topic key, and
    every supporting location. A source is preferred only when the assessment
    resolved the conflict from approval and version metadata; an unknown
    authority keeps the conflict open for human verification.
    """
    topics: list[dict] = []
    for index, conflict in enumerate(conflicts):
        conflict_id = getattr(conflict, "conflict_id", None)
        assessment_key = conflict_id or f"conflict-{index}"
        assessment = dict((assessments or {}).get(assessment_key) or {})
        topic = str(getattr(conflict, "topic", "") or "")
        topic_terms = _content_terms([topic])
        conflict_kind = getattr(conflict, "conflict_kind", "cross_source")
        concept = getattr(conflict, "concept", None)
        attribute = getattr(conflict, "attribute", None)
        topic_key = assessment.get("topic_key") or _conflict_topic_key(
            conflict, concept, attribute
        )
        statements: list[dict] = []
        for statement in getattr(conflict, "statements", []) or []:
            metadata = statement.get("metadata") or {}
            statements.append({
                "source": statement.get("source"),
                "source_file": statement.get("source_file"),
                "location": statement.get("location"),
                "page_number": statement.get("page_number"),
                "section": (
                    statement.get("section")
                    or metadata.get("section")
                    or (statement.get("citation") or {}).get("section")
                ),
                "excerpt": _conflict_excerpt(statement, topic_terms),
                "values": statement.get("conflicting_values") or [],
                "population": (statement.get("eligibility") or {}).get("populations") or [],
                "eligibility": statement.get("eligibility"),
                "concept": statement.get("concept") or concept,
                "attribute": statement.get("attribute") or attribute,
                "concept_label": statement.get("concept_label"),
                "attribute_label": statement.get("attribute_label"),
                "conflict_sentence": statement.get("conflict_sentence"),
                "citation": statement.get("citation"),
                "authority": (
                    evidence_authority.statement_authority(
                        statement, authority_by_source
                    )
                    if authority_by_source is not None
                    else None
                ),
            })
        supporting_locations = assessment.get("supporting_locations") or [
            {
                "source": statement.get("source"),
                "location": statement.get("location"),
                "page_number": statement.get("page_number"),
                "section": statement.get("section"),
                "excerpt": statement.get("excerpt"),
                "values": statement.get("values") or [],
                "citation": statement.get("citation"),
            }
            for statement in statements
        ]
        recommendation = (
            "Do not merge these values. Confirm which document is the "
            "authoritative approved version with the HR/policy owner before "
            "implementing the change."
        )
        if conflict_kind == "same_document":
            recommendation = (
                "Do not apply either section's value. This document contradicts "
                "itself; ask the HR/policy owner to confirm which section is "
                "authoritative and correct or withdraw the superseded value "
                "before implementing the change."
            )
        resolution_status = assessment.get(
            "resolution_status",
            getattr(conflict, "resolution_status", "unresolved"),
        )
        if resolution_status == "resolved_by_authority":
            preferred = assessment.get("preferred_source") or "the preferred source"
            version = assessment.get("preferred_version")
            version_text = f" (version {version})" if version else ""
            recommendation = (
                f"{preferred}{version_text} is preferred because explicit approval "
                "metadata establishes its authority. Keep the other values on record, "
                "do not merge them, and confirm the approved version with the "
                "HR/policy owner before implementing the change."
            )
        elif assessment.get("reason"):
            recommendation += " " + str(assessment["reason"])
        concept_label = next(
            (
                statement["concept_label"]
                for statement in statements
                if statement.get("concept_label")
            ),
            None,
        )
        attribute_label = next(
            (
                statement["attribute_label"]
                for statement in statements
                if statement.get("attribute_label")
            ),
            None,
        )
        conflicting_values = getattr(conflict, "conflicting_values", []) or []
        description = _conflict_description(
            conflict_kind,
            statements,
            conflicting_values,
            concept_label,
            attribute_label,
        )
        # A readable, evidence-grounded label; the detector's keyword topic is
        # retained only in "topic" for export compatibility.
        label = conflict_subject_label(conflict) or assessment.get("topic_label")
        if not label or label == topic:
            label = None
        topics.append({
            "topic": topic,
            "topic_key": topic_key,
            "topic_group": topic_key,
            "topic_label": label,
            "label": label,
            "description": description,
            "value_summary": _conflict_value_summary(conflicting_values),
            "sources": sorted({
                statement.get("source") or statement.get("source_file") or "Unknown"
                for statement in statements
            }),
            "conflict_id": conflict_id,
            "conflict_class": getattr(
                conflict, "conflict_class", CONFLICT_CLASS_GENUINE
            ),
            "conflict_kind": conflict_kind,
            "disagreement_terms": list(
                getattr(conflict, "disagreement_terms", []) or []
            ),
            "concept": concept,
            "attribute": attribute,
            "concept_label": concept_label,
            "attribute_label": attribute_label,
            "resolution_status": resolution_status,
            "human_verification_required": assessment.get(
                "human_verification_required", True
            ),
            "preferred_source": assessment.get("preferred_source"),
            "authority_classes": assessment.get("authority_classes") or [],
            "authority_assessment": assessment or None,
            "supporting_locations": supporting_locations,
            "statements": statements,
            "conflicting_values": getattr(conflict, "conflicting_values", []) or [],
            "recommendation": recommendation,
        })
    return _dedupe_conflict_topics(topics)


def _canonical_conflict_key(topic: dict) -> tuple:
    """Identity of a conflict for deduplication across report sections.

    Two records are the same conflict only when the topic, kind, participating
    locations/excerpts and conflicting values all match. Distinct entitlement
    conflicts therefore stay separate.
    """
    return (
        topic.get("topic_key"),
        topic.get("conflict_kind"),
        tuple(sorted(
            (
                str(statement.get("source_file") or statement.get("source") or ""),
                statement.get("page_number") or 0,
                re.sub(r"\s+", " ", str(statement.get("excerpt") or "").lower()),
            )
            for statement in topic.get("statements") or []
        )),
        tuple(sorted(
            (str(value.get("unit") or ""), str(value.get("value")))
            for value in topic.get("conflicting_values") or []
        )),
    )


def _dedupe_conflict_topics(topics: list[dict]) -> list[dict]:
    """Keep one canonical record per identical conflict.

    Duplicate records produced by overlapping retrieval comparisons are merged
    into the first canonical record: sources and supporting locations are
    unioned, and ``duplicate_count`` records how many records collapsed into
    it. Nothing distinct is removed.
    """
    canonical: list[dict] = []
    by_key: dict[tuple, dict] = {}
    for topic in topics:
        key = _canonical_conflict_key(topic)
        existing = by_key.get(key)
        if existing is None:
            topic["canonical_conflict_id"] = topic.get("conflict_id") or topic.get("topic_key")
            topic["duplicate_count"] = 1
            by_key[key] = topic
            canonical.append(topic)
            continue
        for source in topic.get("sources") or []:
            if source not in existing["sources"]:
                existing["sources"].append(source)
        existing["sources"] = sorted(existing["sources"])
        for location in topic.get("supporting_locations") or []:
            if location not in existing["supporting_locations"]:
                existing["supporting_locations"].append(location)
        for statement in topic.get("statements") or []:
            if statement not in existing["statements"]:
                existing["statements"].append(statement)
        existing["duplicate_count"] = existing.get("duplicate_count", 1) + 1
    return canonical


def _conflict_topic_matches(terms: set[str], conflicts: list) -> bool:
    """Whether a statement's topic is the topic the sources disagree about.

    A document can be one side of a conflict about one subject (for example,
    entitlement numbers) while a different sentence in it is undisputed. Only
    the conflicting subject taints the statement.
    """
    for conflict in conflicts:
        topic = getattr(conflict, "topic", None)
        if topic is None and isinstance(conflict, dict):
            topic = conflict.get("topic")
        if topic and len(_content_terms([str(topic)]) & terms) >= 2:
            return True
    return False


def build_impact_map(
    elements: ChangeElements,
    chunks: list[RetrievedChunk],
    conflicts: list | None = None,
    scenario: str = "",
    authority_assessments: dict[str, dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Derive the traceable impact map from extracted elements and evidence.

    Returns ``(impacts, conflicts)`` where conflicts is the compact conflict
    topic list. Items the scenario mentions without any retrieved evidence
    become ``potential`` or ``unresolved`` entries inside the map — they are never marked
    confirmed and carry no citation. Pass precomputed conflicts to keep the
    scoping decision (which chunks are relevant) in one place.
    """
    change_terms = _content_terms(elements.changes)
    links = _link_change_terms(chunks, change_terms)
    if conflicts is None:
        conflicts = detect_conflicts(chunks)
    if authority_assessments is None:
        authority_assessments = evidence_authority.assess_conflicts(conflicts, chunks)
    authority_map = evidence_authority.authority_by_source(chunks)
    # Impacts drawing on a source that participates in a cross-source conflict
    # inherit the conflict: their evidence cannot be trusted until the sources
    # agree. A document that contradicts itself in one section, though, still
    # documents unrelated dependencies reliably; only statements on the
    # conflicting topic are marked unresolved, so the same-document sources are
    # kept in a separate set for the evidence-source entry.
    #
    # When explicit approval and version metadata resolve a cross-source
    # conflict, only the non-preferred participants taint impacts: the approved
    # source governs the comparison. Same-document contradictions always taint
    # both sides, because a document's own status cannot settle an internal
    # contradiction.
    conflict_sources: set[str] = set()
    cross_source_conflict_sources: set[str] = set()
    for index, conflict in enumerate(conflicts):
        key = getattr(conflict, "conflict_id", None) or f"conflict-{index}"
        assessment = authority_assessments.get(key) or {}
        preferred = (
            assessment.get("preferred_source")
            if assessment.get("resolution_status") == "resolved_by_authority"
            else None
        )
        conflict_kind = getattr(conflict, "conflict_kind", "cross_source")
        for statement in conflict.statements:
            source = statement["source"]
            if preferred is not None and source == preferred:
                continue
            conflict_sources.add(source)
            if conflict_kind == "cross_source":
                cross_source_conflict_sources.add(source)
    conflict_topics = _conflict_topics_with_evidence(
        conflicts,
        assessments=authority_assessments,
        authority_by_source=authority_map,
    )

    scenario_text = scenario or " ".join(elements.changes)
    scenario_lower = scenario_text.lower()
    # Workflow detection follows the change as the user described it, not only
    # the extracted change phrases, so an extraction that omits detail such as
    # "records leave requests" does not hide the documented operating process.
    workflow_terms = change_terms | _content_terms([scenario_text])
    entities = [entity for entity in elements.entities if not _is_generic_entity(entity)]
    # A filename names a source, never an affected business entity. Keep it
    # separate so it can be represented as evidence instead of an impact card.
    source_entities = [entity for entity in entities if _looks_like_source_filename(entity)]
    entities = [entity for entity in entities if not _looks_like_source_filename(entity)]
    reassignment = bool(_PERSON_REASSIGNMENT_RE.search(scenario_text))
    target_identity_missing = reassignment and not any(
        _record_identity_matches_scenario(chunk, scenario_text) for chunk in chunks
    )
    evidence_names = _person_names_in_evidence(chunks)
    allowed_names = {name for name in evidence_names if name in scenario_lower}
    for entity in entities:
        if entity.lower() in evidence_names:
            allowed_names.add(entity.lower())
    allowed_ids = {token.lower() for token in _CODE_ENTITY_RE.findall(scenario_text)}
    for entity in entities:
        for token in _CODE_ENTITY_RE.findall(entity):
            allowed_ids.add(token.lower())

    impacts: list[dict] = []
    seen_items: dict[tuple[str, str, str], dict] = {}
    counter = 0

    def _find_category_match(entry: dict) -> dict | None:
        category = entry.get("item_category")
        if not category:
            return None
        kind = entry.get("item_kind", "business_entity")
        for existing in impacts:
            if (
                existing.get("item_category") == category
                and existing.get("item_kind", "business_entity") == kind
                and existing["affected_item"].lower() != entry["affected_item"].lower()
            ):
                return existing
        return None

    def _register(entry: dict) -> None:
        nonlocal counter
        key = (
            entry["affected_item"].lower(),
            (entry.get("related_to") or "").strip().lower(),
            entry.get("item_kind", "business_entity"),
        )
        existing = seen_items.get(key)
        merged_by_category = False
        if existing is None:
            existing = _find_category_match(entry)
            merged_by_category = existing is not None
        if existing is not None:
            # If any duplicate source is contradictory, preserve that uncertainty
            # rather than letting whichever chunk happened to rank first win.
            if entry.get("conflict"):
                existing["status"] = "unresolved"
                existing["confidence"] = "low"
                existing["confidence_reason"] = "conflicting source records need reconciliation"
                existing["conflict"] = True
                existing["reason"] = "conflicting retrieved evidence prevents a supported conclusion"
                existing["relationship_supported"] = False
            elif merged_by_category:
                # The same dependency under a different label (an extractor
                # entity such as "HR management system configuration" and the
                # source's own "HR system configuration"). Keep the label the
                # caller already reported, but fill its evidence from the
                # source sentence and only ever upgrade its status.
                if (
                    _DOWNSTREAM_STATUS_RANK.get(entry.get("status"), 0)
                    > _DOWNSTREAM_STATUS_RANK.get(existing.get("status"), 0)
                ):
                    stable_id = existing["id"]
                    stable_item = existing["affected_item"]
                    stable_kind = existing.get("item_kind", "business_entity")
                    # A canonical source-derived label replaces an extractor
                    # label unless the scenario itself names that label.
                    keep_label = bool(re.search(
                        rf"\b{re.escape(stable_item.lower())}\b", scenario_lower
                    ))
                    existing.update(entry)
                    existing["id"] = stable_id
                    existing["affected_item"] = stable_item if keep_label else entry["affected_item"]
                    existing["item_kind"] = stable_kind
                else:
                    if not existing.get("evidence") and entry.get("evidence"):
                        existing["evidence"] = entry["evidence"]
                        existing["chunk_id"] = entry["chunk_id"]
                        existing["citation"] = entry["citation"]
                        existing["matched_change_terms"] = entry["matched_change_terms"]
                    if not existing.get("link_basis"):
                        existing["link_basis"] = entry.get("link_basis")
                existing["item_category"] = entry["item_category"]
            elif entry.get("relationship_supported") and not existing.get("relationship_supported"):
                # A later, source-backed relationship can replace an earlier
                # contextual mention, while keeping the stable report ID.
                stable_id = existing["id"]
                existing.update(entry)
                existing["id"] = stable_id
            return
        seen_items[key] = entry
        counter += 1
        entry["id"] = f"IMP-{counter:03d}"
        impacts.append(entry)

    registered_keys: set[str] = set()

    # A reporting-line move names the employee and both managers. The records
    # can confirm the existing relationship and the current allocation, but not
    # the proposed manager; those three roles are handled together so the
    # same evidence is not reclassified by the generic entity loop.
    reporting_impacts, reporting_consumed = _reporting_line_impacts(
        scenario_text, chunks, change_terms, cross_source_conflict_sources,
    )
    for entry in reporting_impacts:
        _register(entry)
        registered_keys.add(entry["affected_item"].lower())

    # A broad structure question names the project but no employee. The
    # register's recorded employee-to-manager rows are surfaced as existing
    # hierarchy context; none of them is a proposed change.
    context_impacts, context_consumed = _project_reporting_context_impacts(
        scenario_text, chunks, change_terms, cross_source_conflict_sources,
    )
    for entry in context_impacts:
        _register(entry)
        registered_keys.add(entry["affected_item"].lower())
    reporting_consumed |= context_consumed

    for entity in entities:
        if entity.lower() in reporting_consumed:
            continue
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
            # An extractor hypothesis that appears nowhere in the scenario and
            # nowhere in the retrieved evidence is not an impacted entity.
            if not re.search(rf"\b{re.escape(entity.lower())}\b", scenario_lower):
                continue
            confidence, confidence_reason = _confidence_for("unresolved", 0, None)
            unresolved_entry = _impact_entry(
                "", entity, _entity_type_for(entity, None, scenario_text),
                "unresolved",
                confidence,
                confidence_reason,
                "mentioned in the scenario, but no retrieved evidence verifies the entity or its relationship",
                None,
                set(),
                set(),
            )
            unresolved_entry["relationship_supported"] = False
            _register(unresolved_entry)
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
            source_label = _source_basename(best.filename or "The retrieved record")
            reason = (
                f"{source_label} states how {entity} participates in the proposed change; "
                "the relationship is taken from that evidence, not from shared keywords."
            )
        elif linked and not explicitly_named:
            reason = (
                f"evidence shares change terms with {entity}, but the entity was not explicitly "
                "named in the scenario; treat the relationship as inferred"
            )
        else:
            reason = f"evidence names {entity} but does not connect it to the change content"
        if _source_basename(best.filename or "") in cross_source_conflict_sources:
            status = "unresolved"
            confidence = "low"
            confidence_reason = "the supporting source participates in a detected evidence conflict"
            reason = "conflicting evidence prevents confirming this relationship until the sources are reconciled"
        relationship_supported = bool(linked and direct_support and status == "confirmed")
        is_unverified_person_context = bool(
            _PERSON_REASSIGNMENT_RE.search(scenario_text)
            and (
                (_is_allocation_record(best) and not _record_identity_matches_scenario(best, scenario_text))
                or _is_vendor_project_context(best)
            )
        )
        if is_unverified_person_context:
            status = "unresolved"
            confidence = "low"
            confidence_reason = "the source is contextual and does not verify the target employee relationship"
            relationship_supported = False
            reason = (
                f"{_source_basename(best.filename or 'Retrieved source')} contains potentially relevant context for {entity}, "
                "but the target employee is not explicitly matched; it does not establish an impact from the proposed reassignment"
            )
        if target_identity_missing and _business_impact_type(entity, best, scenario_text) == "project":
            # A project named in the scenario is not proof that the reassignment
            # changes it: without the target employee, no allocation or delivery
            # relationship can be verified.
            status = "unresolved"
            confidence = "low"
            confidence_reason = (
                "the target employee is not identified, so the project relationship "
                "cannot be confirmed"
            )
            relationship_supported = False
            reason = (
                f"{entity} is named in the scenario and appears in retrieved records, but "
                "those records do not identify the employee being transferred; the effect "
                "on the project cannot be confirmed"
            )
        entity_entry = _impact_entry(
            "", entity, _business_impact_type(entity, best, scenario_text), status, confidence,
            confidence_reason, reason, best, linked, cross_source_conflict_sources,
            text_override=text_override,
        )
        entity_entry["relationship_supported"] = relationship_supported
        entity_category = _downstream_category_for_label(entity)
        if entity_category:
            entity_entry["item_category"] = entity_category
        _register(entity_entry)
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
                related_status = "inferred"
                if target_identity_missing and _classify_impact_type(item, item) in {"project", "team"}:
                    related_status = "unresolved"
                item_confidence, item_reason_text = _confidence_for(
                    related_status, 0, evidence_chunk
                )
                impact_entry = _impact_entry(
                    "", item, _classify_impact_type(item, item), related_status,
                    item_confidence, item_reason_text,
                    f"named in a documented relationship with {entity} in "
                    f"{evidence_chunk.filename}; the relationship indicates where to "
                    "investigate and is not proof of operational dependence",
                    evidence_chunk, set(), cross_source_conflict_sources,
                    evidence_text=rel_sentence,
                    related_to=entity,
                )
                impact_entry["relationship_supported"] = not bool(
                    _PERSON_REASSIGNMENT_RE.search(scenario_text)
                    and not _record_identity_matches_scenario(evidence_chunk, scenario_text)
                )
                _register(impact_entry)

    # A retrieved record that names the operating workflow and shares the
    # change's own terms identifies the process the change targets. It is
    # inferred: the record documents the current steps, not how the change
    # alters each of them. This keeps a process impact visible even when the
    # scenario's extracted entities were phrased differently.
    existing_procedures = [
        impact.get("affected_item", "")
        for impact in impacts
        if impact.get("item_kind", "business_entity") != "evidence_source"
        and impact.get("impact_type") == "procedure"
    ]
    for chunk in chunks:
        if _is_person_record(chunk) or _is_incident_record(chunk):
            continue
        workflow = _documented_workflow(chunk, workflow_terms)
        if workflow is None:
            continue
        name = workflow["name"]
        if name.lower() in registered_keys:
            continue
        name_terms = _content_terms([name])
        if any(len(name_terms & _content_terms([existing])) >= 2 for existing in existing_procedures):
            continue
        workflow_conflicted = _conflict_topic_matches(workflow["terms"], conflicts)
        status = "unresolved" if workflow_conflicted else "inferred"
        confidence = (
            "low" if workflow_conflicted or len(workflow["terms"]) < 3
            else "medium"
        )
        confidence_reason = (
            "the workflow source is part of a conflict about a related topic"
            if workflow_conflicted
            else "the source describes the operating workflow and shares the change's own terms"
        )
        entry = _impact_entry(
            "", name, "procedure", status, confidence, confidence_reason,
            f"{_source_basename(chunk.filename or 'The retrieved record')} documents the "
            f"current operating workflow {name}; the proposed change targets this "
            "process, so its steps and approvals may need to change.",
            chunk, workflow["terms"],
            conflict_sources if workflow_conflicted else set(),
            evidence_text=workflow["sentence"],
        )
        entry["relationship_supported"] = not workflow_conflicted
        entry["link_basis"] = "documented_workflow"
        _register(entry)
        registered_keys.add(name.lower())

    # Downstream dependency discovery: a policy sentence that names what the
    # change can affect ("... can affect HR system rules, employee balances,
    # manager approvals ...") is direct evidence for those impacts. The item,
    # its status, and its excerpt all come from that sentence; nothing is
    # reported merely because it appears in the scenario.
    downstream_records = _downstream_impact_records(
        chunks,
        workflow_terms,
        subject_terms=change_terms,
        scenario_text=scenario_text,
    )
    for downstream in _downstream_impact_entries(downstream_records, conflicts):
        label = downstream["label"]
        status = downstream["status"]
        chunk = downstream["chunk"]
        sentence = downstream["sentence"]
        conflicted = status == "unresolved"
        if conflicted:
            confidence = "low"
            confidence_reason = (
                "conflicting source documents leave the authoritative value unresolved"
            )
            reason = (
                f"{_source_basename(chunk.filename or 'The retrieved record')} lists "
                f"{label.lower()} as a dependency of this change, but the conflicting "
                "policy sources disagree about the entitlement values; HR validation "
                "is required before it can be treated as settled."
            )
        else:
            confidence = (
                "high" if status == "confirmed"
                else "medium" if status == "inferred" else "low"
            )
            confidence_reason = {
                "confirmed": "the source states the dependency directly",
                "inferred": "the source states that the change can affect this item",
                "potential": "the source lists this item as a potential impact",
            }[status]
            verb = {
                "confirmed": "documents that this change directly affects",
                "inferred": "states that this change can affect",
                "potential": "lists as a potential impact of this change",
            }[status]
            reason = (
                f"{_source_basename(chunk.filename or 'The retrieved record')} "
                f"{verb} {label.lower()}."
            )
        entry = _impact_entry(
            "", label, downstream["impact_type"], status, confidence,
            confidence_reason, reason, chunk, downstream["terms"],
            conflict_sources if conflicted else set(),
            evidence_text=sentence,
            preserve_evidence_text=True,
        )
        entry["relationship_supported"] = not conflicted
        entry["link_basis"] = "downstream_dependency"
        entry["dependency_category"] = downstream["category"]
        entry["item_category"] = downstream["category"]
        _register(entry)
        registered_keys.add(label.lower())

    # Supporting documents remain represented as sources, not affected
    # business entities. The caller separates these entries before scoring and
    # presenting the business impact map.
    for entity in source_entities:
        basename = _source_basename(entity)
        match = next(
            (
                chunk for chunk in chunks
                if _source_basename(chunk.filename or "").lower() == basename.lower()
            ),
            None,
        )
        if match is None:
            continue
        _register(
            _impact_entry(
                "", basename, "evidence_source", "unresolved", "low",
                "the scenario references this source; it is supporting evidence, "
                "not an affected business entity",
                "the scenario names this source as supporting material for the change",
                match, set(), cross_source_conflict_sources,
                item_kind="evidence_source",
            )
        )

    docs_with_change: dict[str, RetrievedChunk] = {}
    for chunk in chunks:
        linked = links.get(chunk.id) or set()
        if (
            len(linked) >= 2
            and _max_sentence_links(chunk, linked) >= 2
            and (chunk.filename or "") not in docs_with_change
        ):
            docs_with_change[chunk.filename or "Unknown"] = chunk
    # Incident scenarios need the policy and response evidence used to guide
    # the analysis even when their wording differs from the scenario. These
    # remain evidence sources, never affected business entities or risk items.
    if _SECURITY_SCENARIO_RE.search(scenario_text or ""):
        security_terms = {
            "security", "incident", "response", "access", "unauthorized",
            "containment", "escalation", "policy", "employee", "data",
        }
        for chunk in chunks:
            metadata = chunk.metadata or {}
            label = " ".join((
                chunk.filename or "",
                str(metadata.get("document_title") or ""),
            )).lower()
            body_terms = _chunk_terms(chunk)
            if (
                any(marker in label for marker in ("security", "incident", "access control", "response"))
                and len(security_terms & body_terms) >= 2
            ):
                docs_with_change.setdefault(chunk.filename or "Unknown", chunk)
    # Both sides of a detected conflict are supporting evidence, including a
    # superseded copy that version-preference dropped from the fused retrieval
    # path. They stay separate and unresolved rather than being merged.
    conflict_chunk_ids = {
        statement.get("chunk_id")
        for conflict in conflicts
        for statement in (getattr(conflict, "statements", None) or [])
    }
    for chunk in chunks:
        if chunk.chunk_id in conflict_chunk_ids:
            docs_with_change.setdefault(chunk.filename or "Unknown", chunk)
    for filename, chunk in docs_with_change.items():
        linked = set(links.get(chunk.id, set()))
        if _SECURITY_SCENARIO_RE.search(scenario_text or ""):
            security_query_terms = _content_terms([
                "security incident response policy escalation reporting containment "
                "employee responsibilities access control"
            ])
            linked |= _chunk_terms(chunk) & security_query_terms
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
                "supporting evidence retrieved for this change; the record is cited directly "
                "rather than restated as a separate business entity",
                chunk, linked, conflict_sources,
                text_override=text_override,
                item_kind="evidence_source",
            )
        )

    return impacts, conflict_topics


# ── Risk scoring & explainable factors ──────────────────────────────────────


def evaluate_risk_factors(
    impacts: list[dict],
    conflicts: list[dict] | None = None,
    assumptions: list[str] | None = None,
    scenario_text: str = "",
    chunks: list[RetrievedChunk] | None = None,
    resource_conflicts: dict | None = None,
    change_statements: list[str] | None = None,
) -> tuple[list[dict], dict]:
    """Evaluate the seven enterprise risk factors with explicit evidence support.

    Only confirmed or inferred business impacts can raise risk. A factor that is
    relevant but cannot be grounded is returned as NOT ASSESSED with a null
    contribution: it is never converted into a zero-risk judgement, and missing
    information is reported separately from the score.
    """
    conflicts = conflicts or []
    assumptions = assumptions or []
    chunks = chunks or []
    resource_conflicts = resource_conflicts or {}

    business_impacts = [
        imp for imp in impacts
        if imp.get("item_kind", "business_entity") != "evidence_source"
    ]
    supported: list[dict] = []
    seen_relationships: set[tuple[str, str]] = set()
    for impact in _supported_impacts(impacts):
        relationship = (
            str(impact.get("affected_item", "")).strip().lower(),
            str(impact.get("related_to") or "").strip().lower(),
        )
        if relationship in seen_relationships:
            continue
        seen_relationships.add(relationship)
        supported.append(impact)
    inferred_impacts = [imp for imp in supported if imp.get("status") == "inferred"]

    scenario_text = scenario_text or ""
    scenario_lower = scenario_text.lower()
    change_terms = _content_terms([scenario_text])
    # The user's scenario often contains instructions ("identify the reporting
    # manager ...") that are not part of the change. Financial and schedule
    # evidence must overlap the extracted change statements themselves.
    change_statements = change_statements or []
    subject_terms = (
        _content_terms(change_statements) if change_statements else change_terms
    )
    named_terms = _named_entity_terms(scenario_text)
    is_person_reassignment = bool(_PERSON_REASSIGNMENT_RE.search(scenario_text))
    is_vendor_change = is_vendor_change_scenario(scenario_text)
    vendor_name = _vendor_name_from_evidence(chunks) if is_vendor_change else None
    vendor_scope = _vendor_service_scope(chunks) if is_vendor_change else None

    target_matched = any(_record_identity_matches_scenario(chunk, scenario_text) for chunk in chunks)
    target_identity_missing = is_person_reassignment and not target_matched
    vendor_project_links = _vendor_project_links(chunks, vendor_name)
    # A documented project relationship is not proof that the project still
    # consumes the service, so vendor termination dependencies stay unverified
    # until an explicit workload dependency is retrieved.
    vendor_dependencies_unverified = is_vendor_change
    vendor_scope_chunk = _vendor_scope_chunk(chunks) if is_vendor_change else None
    vendor_project_link_chunks = (
        _vendor_project_link_chunks(chunks, vendor_name) if is_vendor_change else []
    )
    notice_period = _notice_period_evidence(chunks) if is_vendor_change else None
    explicit_plan_absence = (
        _explicit_plan_absence(chunks, vendor_name or "") if is_vendor_change else None
    )
    vendor_label = vendor_name or "the vendor"

    def _citations(values: list) -> list:
        seen: list = []
        for value in values:
            if value and value not in seen:
                seen.append(value)
        return seen

    def _factor(
        key: str,
        applicable: bool,
        *,
        severity: int | None = None,
        likelihood: int | None = None,
        support: str = "unverified",
        explanation: str = "",
        citations: list | None = None,
        missing: list | None = None,
    ) -> dict:
        assessed = applicable and support in {"verified", "partial"} and severity is not None
        return {
            "factor_key": key,
            "name": RISK_FACTOR_DEFAULTS[key]["name"],
            "applicable": applicable,
            "default_weight": RISK_FACTOR_DEFAULTS[key]["default_weight"],
            "severity": severity if assessed else None,
            "likelihood": likelihood if assessed else None,
            "evidence_support": support if applicable else "not_applicable",
            "assessment_status": ("NOT ASSESSED" if applicable and not assessed
                                  else "assessed" if assessed else "not applicable"),
            "explanation": explanation,
            "citations": _citations(citations or []),
            "missing_information": list(missing or []),
        }

    # 1. Operational impact — service interruption and operational capacity.
    op_impacts = [
        imp for imp in supported
        if imp.get("impact_type") in {"system", "integration", "procedure", "service"}
    ]
    if is_vendor_change:
        if vendor_scope:
            # The contract proves what the vendor provides. It does not prove
            # that live workflows depend on each service or that a transition
            # is ready, so disruption is a potential consequence, not a
            # confirmed one.
            op = _factor(
                "operational_impact", True, severity=3, likelihood=3, support="partial",
                explanation=(
                    f"The retrieved contract confirms that {vendor_label} provides "
                    f"{vendor_scope}. It does not establish which live workflows depend "
                    "on each service or whether a replacement is ready, so operational "
                    "disruption is a potential consequence, not a confirmed one."
                ),
                citations=[detail_from_chunk(vendor_scope_chunk)] if vendor_scope_chunk else [],
                missing=[
                    "Which business workflows and systems actually consume each contracted service.",
                ],
            )
            op["confirmed_service_scope"] = vendor_scope
            op["potential_consequence"] = (
                "Operational disruption is a potential consequence if dependent "
                "workflows are not transitioned before termination."
            )
        else:
            op = _factor(
                "operational_impact", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: no retrieved contract establishes which services the vendor provides, "
                    "so operational interruption cannot be evaluated."
                ),
                missing=["The vendor's contracted service scope."],
            )
    elif op_impacts:
        confirmed_op = [imp for imp in op_impacts if imp.get("status") == "confirmed"]
        op_names = [imp.get("affected_item", "") for imp in op_impacts]
        op = _factor(
            "operational_impact", True,
            severity=min(5, max(2, len(op_impacts) + 1)),
            likelihood=4 if confirmed_op else 3,
            support="verified" if confirmed_op else "partial",
            explanation=(
                f"Direct operational workflows and system dependencies ({', '.join(op_names[:2])}) "
                "are affected by the proposed change."
                if confirmed_op else
                f"Retrieved evidence documents operational workflows ({', '.join(op_names[:2])}) "
                "that the proposed change targets, but the effect on each step is not confirmed."
            ),
            citations=[imp.get("citation") for imp in op_impacts],
        )
    elif is_person_reassignment:
        # A reassignment changes who performs the source team's work even when
        # the individual is not yet identified; erasing the factor would make
        # the uncovered operational risk look like low risk.
        reassignment_ops = [
            imp for imp in supported
            if imp.get("impact_type") in {"project", "team"}
        ]
        if reassignment_ops:
            op = _factor(
                "operational_impact", True, severity=2, likelihood=3, support="partial",
                explanation=(
                    "The reassignment would remove capacity from the source project's "
                    "operating team; the day-to-day work affected is not fully documented."
                ),
                citations=[imp.get("citation") for imp in reassignment_ops],
                missing=["The source team's active operating responsibilities and coverage plan."],
            )
        else:
            op = _factor(
                "operational_impact", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: no retrieved record establishes which operating team or "
                    "workflow loses capacity if this employee moves."
                ),
                missing=["The source team's operating responsibilities and coverage plan."],
            )
    else:
        op = _factor("operational_impact", False)

    # 2. Project delivery impact — milestones, deliverables, dependency conflicts.
    proj_impacts = [
        imp for imp in supported
        if imp.get("impact_type") == "project" or "project" in imp.get("affected_item", "").lower()
    ]
    if is_vendor_change:
        if vendor_project_links:
            pd = _factor(
                "project_delivery_impact", True,
                severity=min(5, max(3, len(vendor_project_links) + 1)),
                likelihood=3,
                support="partial",
                explanation=(
                    f"Documented vendor-to-project relationships ({', '.join(vendor_project_links[:3])}) "
                    "indicate delivery exposure; active workload dependence is not proven by the register."
                ),
                citations=(
                    [detail_from_chunk(c) for c in vendor_project_link_chunks[:2]]
                    or [imp.get("citation") for imp in proj_impacts][:2]
                ),
                missing=["Confirmation that the linked projects still consume the vendor's services."],
            )
        else:
            pd = _factor(
                "project_delivery_impact", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: no retrieved record ties active projects to the vendor's services, "
                    "so delivery impact cannot be evaluated."
                ),
                missing=["Active project dependencies on the vendor's services."],
            )
    elif target_identity_missing:
        pd = _factor(
            "project_delivery_impact", True, support="unverified",
            explanation=(
                "NOT ASSESSED: the target employee is not identified, so the projects and milestones "
                "affected by the reassignment cannot be determined."
            ),
            missing=["Identification of the target employee and affected project milestone schedules."],
        )
    elif proj_impacts:
        confirmed_proj = [imp for imp in proj_impacts if imp.get("status") == "confirmed"]
        proj_names = [imp.get("affected_item", "") for imp in proj_impacts]
        if confirmed_proj:
            likelihood = 4
            explanation = (
                f"Active delivery commitments and deliverables for {', '.join(proj_names[:2])} "
                "are directly affected."
            )
        else:
            # The source says the item can be affected; it does not establish a
            # dated commitment or a deliverable that the change disrupts.
            likelihood = 3
            explanation = (
                f"Retrieved evidence states that {', '.join(proj_names[:2])} may be affected, "
                "but no dated delivery commitment or milestone is confirmed, so the "
                "impact is plausible rather than established."
            )
        pd = _factor(
            "project_delivery_impact", True,
            severity=min(5, max(3, len(proj_impacts) + 1)),
            likelihood=likelihood,
            support="verified" if confirmed_proj else "partial",
            explanation=explanation,
            citations=[imp.get("citation") for imp in proj_impacts],
        )
    elif is_person_reassignment:
        pd = _factor(
            "project_delivery_impact", True, support="unverified",
            explanation=(
                "NOT ASSESSED: no retrieved record ties the source or destination project "
                "to a dated delivery commitment affected by this reassignment."
            ),
            missing=["Source and destination project milestones, deliverables, and deadlines."],
        )
    else:
        pd = _factor("project_delivery_impact", False)

    # 3. Resource and personnel impact — allocation, skills, capacity.
    team_impacts = [
        imp for imp in supported
        if imp.get("impact_type") == "team" or "team" in imp.get("affected_item", "").lower()
    ]
    records = resource_conflicts.get("records") or []
    if target_identity_missing:
        rp = _factor(
            "resource_personnel_impact", True, support="unverified",
            explanation=(
                "NOT ASSESSED: the target employee is not identified, so skills, availability, "
                "allocation, and backup capacity are NOT VERIFIED."
            ),
            missing=[
                "Target employee identity.",
                "Skills, availability, and existing project allocations.",
            ],
        )
    elif resource_conflicts.get("overallocation_detected") or (
        (resource_conflicts.get("recorded_active_allocation_total_percent") or 0) > 100
    ):
        total = resource_conflicts.get("recorded_active_allocation_total_percent")
        rp = _factor(
            "resource_personnel_impact", True, severity=4, likelihood=4, support="verified",
            explanation=(
                f"Recorded active allocation totals {total}% for this employee; "
                "the change has no evidenced slack to absorb."
            ),
            citations=[record.get("citation") for record in records],
            missing=["Approved backfill staffing plan."],
        )
    elif records:
        rp = _factor(
            "resource_personnel_impact", True, severity=2, likelihood=3, support="verified",
            explanation=(
                "An active allocation record was retrieved; reallocation requires a "
                "confirmed capacity adjustment for the teams involved."
            ),
            citations=[record.get("citation") for record in records],
        )
    elif resource_conflicts.get("reporting_context_records"):
        # A broad reporting-structure question: the register proves that the
        # project's reporting lines exist, but not which employee or line the
        # proposed change would alter. That is partial support, not a conflict.
        context_records = resource_conflicts["reporting_context_records"]
        project_label = resource_conflicts.get("reporting_context_project") or "the named project"
        rp = _factor(
            "resource_personnel_impact", True, severity=2, likelihood=2, support="partial",
            explanation=(
                f"The allocation register documents {len(context_records)} employee "
                f"assignment{'s' if len(context_records) != 1 else ''} on {project_label} "
                "with recorded reporting managers. A reporting-structure change would alter "
                "these management responsibilities, but the scenario names neither the "
                "employee nor the relationship being changed, so the specific capacity "
                "effect is not established."
            ),
            citations=[record.get("citation") for record in context_records[:3]],
            missing=[
                "The employee and reporting relationship the proposed change applies to.",
                "Approved backfill or capacity plan for the affected team.",
            ],
        )
    elif team_impacts:
        confirmed_team = [imp for imp in team_impacts if imp.get("status") == "confirmed"]
        rp = _factor(
            "resource_personnel_impact", True, severity=2, likelihood=3,
            support="verified" if confirmed_team else "partial",
            explanation="Team responsibilities and organizational alignment are affected.",
            citations=[imp.get("citation") for imp in team_impacts],
        )
    elif is_person_reassignment:
        rp = _factor(
            "resource_personnel_impact", True, support="unverified",
            explanation=(
                "NOT ASSESSED: no allocation record confirms the employee's current projects, "
                "allocation percentage, or available backup capacity."
            ),
            missing=["Current allocation, responsibilities, and backup capacity."],
        )
    else:
        rp = _factor("resource_personnel_impact", False)

    # 4. Financial impact — only rated when the contractual basis is in evidence.
    has_finance_scenario = bool(_FINANCE_TERM_RE.search(scenario_text))
    penalty_chunks = [c for c in chunks if "penalty" in (c.text or "").lower() or "termination fee" in (c.text or "").lower()]
    amount_re = re.compile(r"(?:[$£€]\s?\d|\b\d{1,3}(?:,\d{3})+\b|\b\d+\s?(?:k|thousand|million)\b)", re.IGNORECASE)
    penalties_with_amount = [c for c in penalty_chunks if amount_re.search(c.text or "")]
    if is_vendor_change:
        if penalties_with_amount:
            fin = _factor(
                "financial_impact", True, severity=3, likelihood=3, support="verified",
                explanation="The retrieved contract states a quantified termination charge.",
                citations=[detail_from_chunk(c) for c in penalties_with_amount[:1]],
            )
        elif penalty_chunks:
            fin = _factor(
                "financial_impact", True, severity=2, likelihood=2, support="partial",
                explanation=(
                    "Contract language references termination charges, but the amount and "
                    "basis are not stated in the retrieved text."
                ),
                citations=[detail_from_chunk(c) for c in penalty_chunks[:1]],
                missing=["The termination fee amount and its contractual basis."],
            )
        else:
            fin = _factor(
                "financial_impact", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: no retrieved contract clause states termination charges, "
                    "fees, or penalties, so financial exposure cannot be estimated."
                ),
                missing=["Termination clauses, fees, and penalty schedule."],
            )
    else:
        # A financial word in a retrieved document is not financial risk. The
        # sentence must also carry the change's own terms, otherwise the factor
        # stays NOT ASSESSED and contributes no points.
        finance_evidence = _change_linked_finance_evidence(
            chunks,
            change_terms,
            scenario_text,
            subject_terms=subject_terms,
            named_terms=named_terms,
        )
        finance_mentioned = has_finance_scenario or any(
            _FINANCE_TERM_RE.search(c.text or "") for c in chunks
        )
        if finance_evidence:
            fin = _factor(
                "financial_impact", True,
                severity=3 if finance_evidence["amount"] else 2,
                likelihood=3,
                support="verified" if finance_evidence["amount"] else "partial",
                explanation=(
                    "A retrieved statement associates a quantified financial term with the "
                    f"proposed change: “{finance_evidence['sentence']}”."
                    if finance_evidence["amount"] else
                    "A retrieved statement associates a financial term with the proposed "
                    f"change, but no amount is stated: “{finance_evidence['sentence']}”."
                ),
                citations=[detail_from_chunk(finance_evidence["chunk"])],
                missing=[] if finance_evidence["amount"] else [
                    "The quantified cost, fee, or financial basis of this change."
                ],
            )
        elif finance_mentioned:
            fin = _factor(
                "financial_impact", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: financial terms appear in the scenario or retrieved records, "
                    "but no retrieved statement connects one to the proposed change, so no "
                    "financial risk is assigned."
                ),
                missing=[
                    "A retrieved statement linking a cost, budget, fee, pricing, or "
                    "compensation term to this change."
                ],
            )
        else:
            fin = _factor("financial_impact", False)

    # 5. Security and compliance impact — access, policy, regulatory obligations.
    sec_impacts = [
        imp for imp in supported
        if imp.get("impact_type") == "policy"
        or any(word in imp.get("affected_item", "").lower()
               for word in ("security", "incident", "access", "policy", "handbook"))
    ]
    # A security-relevant scenario can retrieve a policy trigger without any
    # record establishing which permissions change. That is an unassessed
    # security factor, not an inapplicable one.
    sec_related = [
        imp for imp in business_impacts
        if imp.get("impact_type") == "policy"
        or any(word in imp.get("affected_item", "").lower()
               for word in ("security", "incident", "access", "policy", "handbook"))
    ]
    security_scenario = bool(
        _SECURITY_SCENARIO_RE.search(scenario_text)
        or any(word in scenario_lower for word in ("security", "incident", "access", "compliance"))
    )
    if security_scenario and sec_impacts:
        confirmed_sec = [imp for imp in sec_impacts if imp.get("status") == "confirmed"]
        sec = _factor(
            "security_compliance_impact", True, severity=4, likelihood=4,
            support="verified" if confirmed_sec else "partial",
            explanation=(
                "Security response protocols, access control policy, and compliance reporting "
                "are implicated by the change."
            ),
            citations=[imp.get("citation") for imp in sec_impacts],
        )
    elif sec_impacts:
        confirmed_sec = [imp for imp in sec_impacts if imp.get("status") == "confirmed"]
        sec = _factor(
            "security_compliance_impact", True, severity=2, likelihood=3,
            support="verified" if confirmed_sec else "partial",
            explanation=(
                f"Governance policy '{sec_impacts[0].get('affected_item', 'Policy')}' "
                "requirements are affected by the change."
            ),
            citations=[imp.get("citation") for imp in sec_impacts],
        )
    elif security_scenario and sec_related:
        sec = _factor(
            "security_compliance_impact", True, support="unverified",
            explanation=(
                "NOT ASSESSED: the scenario raises access/security implications and a "
                "retrieved policy links access review to role, project, designation, or "
                "responsibility changes, but no record states which permissions or "
                "systems are affected for this employee."
            ),
            citations=[imp.get("citation") for imp in sec_related],
            missing=[
                "The specific access permissions, systems, owners, and approval route "
                "affected by this change.",
            ],
        )
    else:
        sec = _factor("security_compliance_impact", False)

    # 6. Dependency and transition risk — replacement readiness and handover.
    integration_impacts = [
        imp for imp in supported if imp.get("impact_type") in {"integration", "system"}
    ]
    if is_vendor_change:
        if explicit_plan_absence is not None:
            dt = _factor(
                "dependency_transition_risk", True,
                severity=4, likelihood=4, support="verified",
                explanation=(
                    "A retrieved record explicitly states that a migration or rollback "
                    "plan does not exist (CONFIRMED NOT AVAILABLE), so transition "
                    "readiness cannot be relied on."
                ),
                citations=[detail_from_chunk(explicit_plan_absence)],
                missing=["An approved migration plan and tested rollback procedure."],
            )
        elif vendor_scope or vendor_project_links:
            # Absence from the retrieved set is not proof that no plan exists.
            # The factor stays unassessed and no points are awarded without a
            # source that actually addresses transition readiness.
            dt = _factor(
                "dependency_transition_risk", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: the retrieved evidence establishes the services a "
                    "termination would replace, but no migration, rollback, or transition "
                    "plan was found in the retrieved evidence. This is NOT FOUND IN "
                    "RETRIEVED EVIDENCE, not confirmation that no plan exists."
                ),
                missing=[
                    "Alternative-provider readiness, migration plan, and rollback plan "
                    "(NOT FOUND IN RETRIEVED EVIDENCE).",
                ],
            )
        else:
            dt = _factor(
                "dependency_transition_risk", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: the transition scope cannot be determined from the retrieved evidence."
                ),
                missing=["Service scope and migration plan (NOT FOUND IN RETRIEVED EVIDENCE)."],
            )
    elif integration_impacts or is_person_reassignment:
        # An interface or a reassignment establishes that a transition exists,
        # not that its steps are known. Without a retrieved sentence that ties
        # a migration, cutover, handover, or rollback step to this change, the
        # factor stays unassessed and awards no points.
        transition_evidence = _change_linked_transition_evidence(chunks, change_terms)
        if transition_evidence:
            dt = _factor(
                "dependency_transition_risk", True, severity=3, likelihood=3, support="partial",
                explanation=(
                    "Retrieved evidence ties a transition step to the proposed change "
                    f"(\"{transition_evidence['sentence']}\"), so synchronized cutover, "
                    "handover, and downstream integration testing carry delivery risk."
                ),
                citations=[detail_from_chunk(transition_evidence["chunk"])],
                missing=["API contract testing and an approved downstream migration plan."],
            )
        else:
            dt = _factor(
                "dependency_transition_risk", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: the change has a system, integration, or personnel "
                    "transition surface, but the retrieved evidence does not describe a "
                    "migration, cutover, handover, or rollback step that connects the "
                    "transition to the proposed change. This is NOT FOUND IN RETRIEVED "
                    "EVIDENCE, not confirmation that no plan exists."
                ),
                missing=[
                    "A migration, cutover, handover, or rollback plan tied to this change "
                    "(NOT FOUND IN RETRIEVED EVIDENCE)."
                ],
            )
    else:
        dt = _factor("dependency_transition_risk", False)

    # 7. Deadline and contractual risk — notice periods and hard dates.
    if is_vendor_change:
        if notice_period and notice_period["status"] == "VERIFIED":
            immediate = bool(re.search(r"\bimmediate(?:ly)?\b", scenario_lower))
            clause = notice_period.get("clause")
            source = notice_period.get("source") or "the retrieved contract"
            location = notice_period.get("location")
            source_text = source
            if location and location != clause:
                source_text += f", {location}"
            clause_text = f" in {clause}" if clause else ""
            dc = _factor(
                "deadline_contractual_risk", True,
                severity=4, likelihood=5 if immediate else 2, support="verified",
                explanation=(
                    f"The retrieved contract states a {notice_period['duration']} notice "
                    f"period{clause_text} (source: {source_text}). "
                    + (
                        "The scenario describes an immediate termination, which would "
                        "breach that clause."
                        if immediate else
                        "Termination must observe that notice period before it can take effect."
                    )
                ),
                citations=[notice_period.get("citation")],
            )
            dc["notice_period"] = notice_period
        else:
            note = (notice_period or {}).get("note") or (
                "No retrieved record states a notice period or termination clause."
            )
            dc = _factor(
                "deadline_contractual_risk", True, support="unverified",
                explanation=(
                    f"NOT VERIFIED: {note} The notice period cannot be scored until the "
                    "executed contract clause is retrieved."
                ),
                missing=[
                    "The exact notice period, its executed-contract clause, and its "
                    "source location (NOT VERIFIED in retrieved evidence).",
                ],
            )
            dc["notice_period"] = notice_period
    else:
        matched_allocation_end = bool(
            is_person_reassignment
            and any(
                _record_identity_matches_scenario(chunk, scenario_text)
                and _record_field_value(chunk.text or "", "Allocation End", "End Date")
                for chunk in chunks
            )
        )
        deadline_context = bool(
            _DEADLINE_MENTION_RE.search(scenario_text)
            or matched_allocation_end
            or any(
                imp.get("impact_type") in {
                    "project", "deliverable", "milestone", "contractual_obligation",
                }
                for imp in supported
            )
            or any(
                len(change_terms & _chunk_terms(chunk)) >= 2
                and (
                    _DEADLINE_MENTION_RE.search(chunk.text or "")
                    or _HARD_DATE_RE.search(chunk.text or "")
                )
                for chunk in chunks
            )
        )
        commitment = (
            _deadline_commitment_evidence(
                chunks,
                change_terms,
                scenario_text,
                is_person_reassignment,
                subject_terms=subject_terms,
                named_terms=named_terms,
            )
            if deadline_context else None
        )
        if commitment:
            source_label = _source_basename(
                commitment["chunk"].filename or "The retrieved record"
            )
            dc = _factor(
                "deadline_contractual_risk", True,
                severity=3, likelihood=3, support="verified",
                explanation=(
                    f"{source_label} states a committed date connected to this change: "
                    f"“{commitment['sentence']}”."
                    if commitment["basis"] == "dated_commitment" else
                    f"The allocation record for the employee named in the scenario states an "
                    f"end date of {commitment['date']}; the change's schedule is constrained "
                    "by that recorded allocation end."
                ),
                citations=[detail_from_chunk(commitment["chunk"])],
            )
        elif deadline_context:
            dc = _factor(
                "deadline_contractual_risk", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: retrieved records mention dates or deadlines, but none is "
                    "stated as a deadline or committed end date of the proposed change. "
                    "Allocation end dates and general schedule mentions are not treated as "
                    "change deadlines."
                    if _chunks_mention_deadlines(chunks) else
                    "NOT ASSESSED: no retrieved record states a deadline, milestone date, or "
                    "committed end date for the proposed change."
                ),
                missing=[
                    "A retrieved statement that commits this change, or an affected "
                    "deliverable, to a specific date.",
                ],
            )
        elif is_person_reassignment:
            dc = _factor(
                "deadline_contractual_risk", True, support="unverified",
                explanation=(
                    "NOT ASSESSED: no retrieved record states the affected project milestones "
                    "or allocation end dates."
                ),
                missing=["Project milestone dates and allocation end dates."],
            )
        else:
            dc = _factor("deadline_contractual_risk", False)

    raw_factors = [op, pd, rp, fin, sec, dt, dc]
    applicable = [factor for factor in raw_factors if factor["applicable"]]
    if not applicable:
        raw_factors[0]["applicable"] = True
        raw_factors[0]["assessment_status"] = "NOT ASSESSED"
        raw_factors[0]["explanation"] = (
            "NOT ASSESSED: no relevant operational evidence was retrieved for this change."
        )
        raw_factors[0]["missing_information"] = [
            "Operational process and system dependency documentation."
        ]
        applicable = [raw_factors[0]]

    weight_sum = sum(factor["default_weight"] for factor in applicable)
    for factor in raw_factors:
        if not factor["applicable"]:
            factor["normalized_weight"] = 0.0
            continue
        factor["normalized_weight"] = round(factor["default_weight"] / weight_sum, 4)

    # Absorb 4-decimal rounding drift into the largest applicable factor so the
    # renormalized weights always sum to exactly 1.0 for audit arithmetic.
    drift = round(1.0 - sum(factor["normalized_weight"] for factor in applicable), 4)
    if drift:
        anchor = max(applicable, key=lambda factor: factor["normalized_weight"])
        anchor["normalized_weight"] = round(anchor["normalized_weight"] + drift, 4)

    for factor in raw_factors:
        if not factor["applicable"]:
            factor["contribution"] = None
            factor["contribution_unrounded"] = None
            factor["score_points"] = 0.0
            continue
        if factor["assessment_status"] == "assessed":
            unrounded = (
                factor["normalized_weight"] * (factor["severity"] / 5.0)
                * (factor["likelihood"] / 5.0) * 100.0
            )
            # The displayed contribution is rounded, but the score is summed
            # from the unrounded values so precision is never lost mid-formula.
            factor["contribution_unrounded"] = unrounded
            factor["contribution"] = round(unrounded, 2)
            factor["score_points"] = unrounded
        else:
            factor["contribution"] = None
            factor["contribution_unrounded"] = None
            factor["score_points"] = 0.0

    unrounded_score = sum(factor["score_points"] for factor in applicable)
    overall_score = round(unrounded_score)
    overall_score = max(0, min(100, int(overall_score)))
    risk_level = risk_level_for_score(overall_score)

    contributing = [factor for factor in applicable if (factor["contribution"] or 0) > 0]
    contributing.sort(key=lambda factor: factor["contribution"], reverse=True)
    top_drivers = [
        f"{factor['name']} (contribution: {factor['contribution']:.1f}/100): {factor['explanation']}"
        for factor in contributing[:3]
    ]
    if not top_drivers:
        top_drivers = [
            "No assessed factor contributed to the score; the change's risk is not established."
        ]
    highest_factor = contributing[0] if contributing else None
    assessed_factors = [factor for factor in applicable if factor["assessment_status"] == "assessed"]
    unassessed_factors = [factor["name"] for factor in applicable if factor["assessment_status"] != "assessed"]
    assessed_weight = sum(factor["normalized_weight"] for factor in assessed_factors)
    applicable_weight = sum(factor["normalized_weight"] for factor in applicable)

    meta = {
        "overall_score": overall_score,
        "unrounded_score": round(unrounded_score, 4),
        "risk_level": risk_level,
        "top_drivers": top_drivers,
        "highest_contributing_factor": highest_factor["name"] if highest_factor else None,
        "unassessed_critical_factors": unassessed_factors,
        "verified_factor_count": sum(factor["evidence_support"] == "verified" for factor in applicable),
        "partial_factor_count": sum(factor["evidence_support"] == "partial" for factor in applicable),
        "unverified_factor_count": sum(factor["evidence_support"] == "unverified" for factor in applicable),
        "assessed_factor_count": len(assessed_factors),
        "applicable_factor_count": len(applicable),
        "weight_coverage": round(assessed_weight / applicable_weight, 4) if applicable_weight else 0.0,
        "evidence_supported_impact_count": len(supported),
        "inferred_impact_count": len(inferred_impacts),
        "target_identity_missing": target_identity_missing,
        "vendor_change": is_vendor_change,
        "vendor_name": vendor_name,
        "vendor_service_scope": vendor_scope,
        "vendor_project_links": vendor_project_links,
        "vendor_dependencies_unverified": vendor_dependencies_unverified,
        "vendor_disruption_status": (
            "potential" if is_vendor_change and vendor_scope else "not_assessed"
        ),
        "vendor_potential_consequence": (
            "Operational disruption is a potential consequence if dependent workflows "
            "are not transitioned before termination."
            if is_vendor_change and vendor_scope else None
        ),
        "notice_period": notice_period,
        "assumption_count": len(assumptions),
    }
    return raw_factors, meta


def _conflict_authority_context(conflicts: list[dict]) -> dict:
    """Compact authority status attached to the risk contract.

    Conflicts resolved by explicit approval/version metadata are reported
    separately from unresolved ones. Only genuine contradictions are counted;
    compatible, complementary and unresolved differences are never treated as
    conflicts. The ranking never approves the change, so the context states
    that human confirmation is still required.
    """
    genuine = [
        conflict for conflict in conflicts or []
        if conflict.get("conflict_class", CONFLICT_CLASS_GENUINE)
        == CONFLICT_CLASS_GENUINE
    ]
    resolved = [
        conflict for conflict in genuine
        if not conflict.get("human_verification_required", True)
    ]
    unresolved = [
        conflict for conflict in genuine
        if conflict.get("human_verification_required", True)
    ]
    preferred = sorted({
        str((conflict.get("authority_assessment") or {}).get("preferred_source"))
        for conflict in resolved
        if (conflict.get("authority_assessment") or {}).get("preferred_source")
    })
    classes = sorted({
        str(item)
        for conflict in genuine
        for item in (conflict.get("authority_classes") or [])
    })
    return {
        "status": (
            "not_applicable" if not genuine
            else "unresolved" if unresolved
            else "ranked_by_explicit_authority"
        ),
        "conflict_count": len(genuine),
        "genuine_conflict_count": len(genuine),
        "resolved_conflict_count": len(resolved),
        "unresolved_conflict_count": len(unresolved),
        "human_verification_required": bool(unresolved),
        "preferred_sources": preferred,
        "authority_classes": classes,
        "human_approval_required": True,
    }


def score_risk(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    scenario_text: str = "",
    chunks: list[RetrievedChunk] | None = None,
    resource_conflicts: dict | None = None,
    change_statements: list[str] | None = None,
) -> dict:
    factors, meta = evaluate_risk_factors(
        impacts,
        conflicts=conflicts,
        assumptions=assumptions,
        scenario_text=scenario_text,
        chunks=chunks,
        resource_conflicts=resource_conflicts,
        change_statements=change_statements,
    )

    unique_relationships: dict[tuple[str, str], dict] = {}
    uncertainty_items: list[str] = []
    for impact in impacts:
        if impact.get("item_kind", "business_entity") == "evidence_source":
            continue
        rel_key = (
            str(impact.get("affected_item", "")).strip().lower(),
            str(impact.get("related_to", "")).strip().lower(),
        )
        if rel_key not in unique_relationships:
            unique_relationships[rel_key] = impact
        if impact.get("relationship_supported", True) is not True or impact.get("status") not in {"confirmed", "inferred"}:
            if impact.get("affected_item"):
                uncertainty_items.append(impact["affected_item"])

    status_counts = {status: 0 for status in IMPACT_CLASSIFICATIONS}
    for impact in unique_relationships.values():
        status = impact.get("status")
        if status in status_counts:
            status_counts[status] += 1

    quality = _evidence_confidence_assessment(
        impacts,
        conflicts,
        assumptions,
        chunks or [],
        scenario_text,
        resource_conflicts or {},
    )
    evidence_confidence = quality["label"]
    evidence_confidence_reason = quality["reason"]

    applicable_factors = [factor for factor in factors if factor["applicable"]]
    assessed_factor_count = meta["assessed_factor_count"]
    unassessed_applicable = [
        factor for factor in applicable_factors
        if factor["assessment_status"] != "assessed"
    ]
    score_assessable = assessed_factor_count > 0
    if not score_assessable:
        assessment_completeness = "none"
    elif unassessed_applicable:
        assessment_completeness = "partial"
    else:
        assessment_completeness = "complete"
    score_label = "Heuristic Risk Score"
    if assessment_completeness == "partial":
        score_label = "Heuristic Risk Score (partial assessment)"
    if score_assessable:
        score_display_note = (
            "Factor contributions are retained unrounded in the API; their sum is "
            f"{meta['unrounded_score']:.4f}, displayed as {meta['overall_score']}/100 "
            "(rounded to the nearest integer)."
        )
    else:
        score_display_note = (
            "No applicable factor could be assessed, so no numeric score or risk band "
            "is displayed."
        )
    contributions = [
        {
            "impact_id": factor["factor_key"],
            "affected_item": factor["name"],
            "severity": factor["severity"],
            "likelihood": factor["likelihood"],
            "normalized_weight": factor["normalized_weight"],
            "status": factor["assessment_status"],
            "evidence_support": factor["evidence_support"],
            "citation": factor["citations"][0] if factor["citations"] else None,
            "evidence": factor["explanation"],
            "missing_information": factor["missing_information"],
            "contribution": factor["contribution"],
            "contribution_unrounded": factor["contribution_unrounded"],
            "score_points": factor["score_points"],
        }
        for factor in applicable_factors
    ]

    return {
        "score": meta["overall_score"],
        "operational_risk_score": meta["overall_score"],
        "unrounded_score": meta["unrounded_score"],
        "score_display_note": score_display_note,
        "score_label": score_label,
        "level": meta["risk_level"],
        "score_assessable": score_assessable,
        "assessment_completeness": assessment_completeness,
        "partial_assessment": assessment_completeness == "partial",
        "display_score": meta["overall_score"] if score_assessable else None,
        "display_level": meta["risk_level"] if score_assessable else "NOT ASSESSED",
        "assessment_status": "assessed" if score_assessable else "not_assessed",
        "formula": RISK_FORMULA,
        "risk_factors": factors,
        "top_risk_drivers": meta["top_drivers"],
        "highest_contributing_factor": meta["highest_contributing_factor"],
        "unassessed_critical_factors": meta["unassessed_critical_factors"],
        "not_assessable": bool(meta["unassessed_critical_factors"]),
        "factor_counts": {
            "verified": meta["verified_factor_count"],
            "partial": meta["partial_factor_count"],
            "unverified": meta["unverified_factor_count"],
            "assessed": meta["assessed_factor_count"],
            "applicable": meta["applicable_factor_count"],
        },
        "weight_coverage": meta["weight_coverage"],
        "target_identity_missing": meta["target_identity_missing"],
        "vendor_context": {
            "is_vendor_change": meta["vendor_change"],
            "vendor_name": meta["vendor_name"],
            "service_scope": meta["vendor_service_scope"],
            "confirmed_service_scope": meta["vendor_service_scope"],
            "project_links": meta["vendor_project_links"],
            "dependencies_unverified": meta["vendor_dependencies_unverified"],
            "operational_disruption": {
                "status": meta["vendor_disruption_status"],
                "potential_consequence": meta["vendor_potential_consequence"],
            },
            "notice_period": meta["notice_period"],
        },
        "weights": {
            "factor_defaults": {key: value["default_weight"] for key, value in RISK_FACTOR_DEFAULTS.items()},
            "normalized_weights": {factor["factor_key"]: factor["normalized_weight"] for factor in factors},
            "normalization": "Weights are renormalized across applicable factors; unassessed factors carry no points.",
        },
        "contributions": contributions,
        "status_counts": status_counts,
        "conflicts_detected": len(conflicts),
        "evidence_authority": _conflict_authority_context(conflicts),
        "evidence_confidence": evidence_confidence,
        "evidence_confidence_reason": evidence_confidence_reason,
        "evidence_confidence_dimensions": quality["dimensions"],
        "evidence_uncertainty": {
            "unresolved_or_potential_items": list(dict.fromkeys(uncertainty_items)),
            "unresolved_assumption_count": len(assumptions),
            "conflict_count": len(conflicts),
            "note": "Evidence uncertainty is reported separately and never increases the risk score.",
        },
        "note": (
            "Deterministic heuristic over 7 explainable risk factors. Scores rank relative operational "
            "risk on a 0-100 scale; they are not calibrated probabilities or outcome predictions. "
            "Factors without verified evidence are reported as NOT ASSESSED, not as zero risk."
        ),
    }


def _evidence_confidence_assessment(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    chunks: list[RetrievedChunk],
    scenario: str,
    resource_conflicts: dict,
) -> dict:
    """Report evidence-quality dimensions without inventing a probability.

    Source reliability and freshness are only assessed when the indexed source
    metadata explicitly carries those facts. Ingestion time alone is not proof
    that the underlying source is current or authoritative.
    """
    person_reassignment = bool(_PERSON_REASSIGNMENT_RE.search(scenario or ""))
    target_matched = any(_record_identity_matches_scenario(chunk, scenario) for chunk in chunks)
    if person_reassignment:
        identity = "matched" if target_matched else "unresolved"
    else:
        identity = "not_applicable"

    supported = [
        impact for impact in impacts
        if impact.get("item_kind") != "evidence_source"
        and impact.get("relationship_supported") is True
        and impact.get("status") in {"confirmed", "inferred"}
    ]
    source_by_id = {chunk.id: chunk for chunk in chunks}
    authoritative_sources = []
    dated_sources = []
    for impact in supported:
        chunk = source_by_id.get(impact.get("chunk_id"))
        metadata = chunk.metadata if chunk else {}
        authority = metadata.get("source_reliability") or metadata.get("authority_level")
        if metadata.get("is_authoritative") is True or str(authority).casefold() in {
            "authoritative", "verified", "trusted",
        }:
            authoritative_sources.append(chunk.id if chunk else impact.get("id"))
        if any(metadata.get(key) for key in ("source_modified_at", "last_modified", "updated_at")):
            dated_sources.append(chunk.id if chunk else impact.get("id"))

    authority_records = evidence_authority.rank_evidence(chunks) if chunks else []
    explicit_authority = [
        record for record in authority_records
        if record.get("classification") != evidence_authority.UNKNOWN
    ]
    authority_class_counts: dict[str, int] = {}
    for record in authority_records:
        key = record.get("classification") or evidence_authority.UNKNOWN
        authority_class_counts[key] = authority_class_counts.get(key, 0) + 1

    quality = {
        "entity_identity_match": {
            "status": identity,
            "detail": "Target employee identity is missing or does not match a retrieved record." if identity == "unresolved" else "No person identity is required for this scenario." if identity == "not_applicable" else "A retrieved employee ID or name matches the scenario.",
        },
        "evidence_directness": {
            "status": (
                "direct" if any(item.get("status") == "confirmed" for item in supported)
                else "inferred_only" if supported
                else "none"
            ),
            "supported_relationship_count": len(supported),
            "confirmed_relationship_count": sum(
                item.get("status") == "confirmed" for item in supported
            ),
        },
        "source_reliability": {
            "status": "documented" if authoritative_sources else "unavailable",
            "source_count_with_explicit_authority": len(authoritative_sources),
        },
        "source_authority": {
            "status": "explicit_metadata_found" if explicit_authority else "unavailable",
            "authority_established": bool(authority_records)
            and len(explicit_authority) == len(authority_records),
            "source_count": len(authority_records),
            "classified_source_count": len(explicit_authority),
            "authority_class_counts": authority_class_counts,
            "note": (
                "Authority is read only from explicit document status, approval, version, "
                "effective-date, revision-date, and owner metadata."
            ),
        },
        "evidence_completeness": {
            "status": "complete" if not assumptions and not resource_conflicts.get("missing_information") and not any(item.get("status") in {"unresolved", "potential"} for item in impacts) else "partial_or_unknown",
            "unresolved_relationship_count": sum(item.get("status") in {"unresolved", "potential"} for item in impacts),
        },
        "contradictory_sources": {
            "status": "present" if conflicts else "none_detected",
            "count": len(conflicts),
            # A conflict about a different subject must not lower confidence in
            # a statement the sources do not dispute.
            "affects_supported_impacts": any(item.get("conflict") for item in supported),
        },
        "source_freshness": {
            "status": "timestamp_available" if dated_sources else "unavailable",
            "source_count_with_source_update_timestamp": len(dated_sources),
        },
    }

    conflict_taints_supported = any(item.get("conflict") for item in supported)
    if conflicts and (not supported or conflict_taints_supported):
        label = "LOW"
        reason = (
            f"Contradictory evidence was detected across {len(conflicts)} topic(s); "
            "confidence stays LOW until the sources are reconciled."
        )
    elif not supported:
        label = "NOT ASSESSED"
        reason = "NOT ASSESSED — insufficient verified evidence to assess the change."
    elif (
        (person_reassignment and identity != "matched")
        or not authoritative_sources
        or not dated_sources
        or quality["evidence_completeness"]["status"] != "complete"
    ):
        label = "LOW"
        reasons = []
        if person_reassignment and identity != "matched":
            reasons.append("the target employee identity is not matched")
        if not authoritative_sources:
            reasons.append("retrieved sources carry no documented authority metadata")
        if not dated_sources:
            reasons.append("retrieved sources carry no source-update timestamp")
        if quality["evidence_completeness"]["status"] != "complete":
            reasons.append("open items or assumptions remain unresolved")
        reason = "Evidence confidence is LOW because " + "; ".join(reasons) + "."
    elif assumptions or resource_conflicts.get("missing_information"):
        label = "MEDIUM"
        reason = "Evidence supports the assessed factors but open assumptions or gaps remain."
    else:
        label = "HIGH"
        reason = "All assessed factors are corroborated by direct, authoritative, complete evidence."
    return {"label": label, "reason": reason, "dimensions": quality}


# ── Action checklist ─────────────────────────────────────────────────────────


def _reassignment_route(
    scenario_text: str,
    impacts: list[dict],
) -> tuple[str | None, str | None]:
    """Read source and destination names only when the scenario states them."""
    def _clean(value: str | None) -> str | None:
        value = re.sub(r"\s+", " ", value or "").strip(" .,:;?")
        # The scenario's trailing rationale ("... to Project Orion, considering
        # resource conflicts, deadlines, ...") describes the decision criteria,
        # not part of the destination's name.
        value = re.split(
            r",?\s+(?:considering|taking into account|with respect to|"
            r"regarding|including|given|while|whilst)\b",
            value,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        value = value.strip(" .,:;?")
        value = re.sub(r"^(?:the|a|an)\s+", "", value, flags=re.IGNORECASE)
        value = re.sub(
            r"^(?:employee|staff member|worker|person|individual|contractor)\s+",
            "",
            value,
            flags=re.IGNORECASE,
        )
        return value or None

    match = re.search(
        r"\bfrom\s+(.+?)\s+to\s+(.+?)(?:[.;]|$)",
        scenario_text or "",
        re.IGNORECASE,
    )
    if match:
        return _clean(match.group(1)), _clean(match.group(2))

    destination_match = re.search(r"\bto\s+(.+?)(?:[.;]|$)", scenario_text or "", re.IGNORECASE)
    destination = _clean(destination_match.group(1)) if destination_match else None
    candidates = [
        impact["affected_item"] for impact in impacts
        if impact.get("impact_type") in {"project", "team"}
    ]
    source = next(
        (candidate for candidate in candidates if candidate.lower() != (destination or "").lower()),
        None,
    )
    return source, destination


_DOWNSTREAM_ACTION_TEXT: dict[str, tuple[str, str]] = {
    "hr_system": (
        "Confirm the HR-system configuration, rules, and balance-calculation tests required before the change is enabled",
        "Approved configuration specification and test evidence for the HR system rules and balance calculations.",
    ),
    "balances": (
        "Confirm how existing, carried and future-approved balances are recalculated under the approved change",
        "An approved calculation rule and authorized employee records showing the treatment of existing and future leave.",
    ),
    "handbook": (
        "Update the referenced handbook section so it matches the approved policy and record the revised location",
        "The revised handbook section and a coordinated effective date.",
    ),
    "manager_guidance": (
        "Update manager approval guidance and confirm the approval route and thresholds required by the change",
        "The updated manager guidance, approval route, and any required system or form change.",
    ),
    "project_coverage": (
        "Confirm project staffing and critical-activity coverage with the responsible project owner",
        "A coverage plan naming critical activities and confirming staffing with the responsible project owner.",
    ),
    "communication": (
        "Prepare employee and manager communications stating what changes, when it takes effect, and where questions are directed",
        "An approved communication plan naming the audience, message, timing, and question route.",
    ),
    "policy_text": (
        "Confirm the approved policy wording, effective date, and transition rules with the HR policy owner",
        "The owner-approved policy text, effective date, and transition treatment for existing and approved leave.",
    ),
}


def _downstream_action(label: str, category: str) -> tuple[str, str]:
    """Action and required evidence for a documented downstream dependency.

    The wording is generic to the dependency category; no owner is named here
    because the source does not name one.
    """
    if category in _DOWNSTREAM_ACTION_TEXT:
        return _DOWNSTREAM_ACTION_TEXT[category]
    return (
        f"Confirm the documented dependency on {label.lower()} and the change it requires",
        f"Documented confirmation of how {label.lower()} must change and the owner who approved it.",
    )


def build_actions(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    contribution_by_item: dict[str, float],
    chunks: list[RetrievedChunk],
    scenario_text: str = "",
) -> list[dict]:
    """Build prioritized actions: what, why, who (only if evidenced), evidence needed.

    Every evidence-derived action is kept: the checklist is never silently cut
    to a fixed count, so consumers receive one action per confirmed or inferred
    impact plus the standing governance actions.
    """
    actions: list[dict] = []
    chunks_by_id = {chunk.id: chunk for chunk in chunks}

    def _add(action: str, rationale: str, owner: str | None, owner_evidence: str | None,
             impact_ids: list[str], kind: str, evidence_required: str) -> None:
        if any(existing["action"].casefold() == action.casefold() for existing in actions):
            return
        idx = len(actions) + 1
        actions.append(
            {
                "id": f"ACT-{idx:03d}",
                "priority": idx,
                "action": action,
                "what": action,
                "rationale": rationale,
                "why": rationale,
                "owner": owner or "Not established by evidence",
                "who": owner or "Not established by evidence",
                "owner_evidence": owner_evidence,
                "evidence_required": evidence_required,
                "impact_ids": impact_ids,
                "kind": kind,
                "status": "proposed",
            }
        )

    is_reassignment = bool(_PERSON_REASSIGNMENT_RE.search(scenario_text or ""))
    is_vendor = is_vendor_change_scenario(scenario_text or "")
    identity_missing = is_reassignment and not any(
        _record_identity_matches_scenario(chunk, scenario_text) for chunk in chunks
    )
    source_item, destination_item = _reassignment_route(scenario_text, impacts)
    source_label = source_item or "the source assignment"
    destination_label = destination_item or "the destination assignment"

    if identity_missing:
        _add(
            f"Identify the employee proposed for transfer to {destination_label}",
            "The retrieved allocation records show people assigned to the affected units, "
            "but none of them is identified as the employee in this change; without the "
            "employee identity no allocation, skill, or delivery effect can be confirmed.",
            None, None, [],
            "identity_verification",
            "An approved reassignment request or employee identification record naming the person.",
        )
        _add(
            f"Verify the target employee's current allocation, role, and responsibilities on {source_label}",
            "Confirming the existing allocation determines which deliverables and teams would "
            "lose capacity if this employee moves.",
            None, None, [],
            "allocation_verification",
            "An authoritative allocation record and current project responsibility details.",
        )
        _add(
            f"Confirm the required role, skills, and expected allocation for {destination_label}",
            "Without the destination requirements, it is unknown whether the employee is "
            "suitable or whether the receiving unit has a genuine need.",
            None, None, [],
            "destination_requirements",
            "The destination staffing plan or approved resource request.",
        )
        _add(
            f"Compare outstanding deliverables and deadlines across both assignments and confirm replacement capacity on {source_label}",
            "The reassignment may create a delivery conflict or an unmanageable capacity gap "
            "if commitments are not compared and backfill is not secured.",
            None, None, [],
            "delivery_and_backfill_check",
            "Current project schedules, milestone records, and a resource plan approved by the responsible manager.",
        )
    elif is_vendor:
        _add(
            "Map active project and workflow dependencies to each contracted service",
            "The contract establishes what the vendor provides, not which workloads "
            "consume it. Termination only affects the projects and workflows that "
            "actually depend on each service, and that dependency set is not yet "
            "documented.",
            None, None, [],
            "dependency_mapping",
            "A dependency matrix naming the projects, systems, and business workflows "
            "that use each contracted service, with owners.",
        )
        _add(
            "Validate the executed contract's notice, renewal, and termination clauses",
            "A termination date can only be set against the executed contract. The "
            "retrieved records do not state the notice duration, so the exact clause, "
            "its duration, and its effective date must be confirmed before acting.",
            None, None, [],
            "contract_clause_validation",
            "The executed contract clause stating the notice period and termination "
            "terms, with its duration and source location.",
        )
        _add(
            "Confirm replacement-service readiness and complete migration testing",
            "A replacement that is not proven ready or tested before cutover would put "
            "dependent workflows at risk.",
            None, None, [],
            "replacement_readiness",
            "Evidence that alternative services are provisioned and a completed "
            "migration test plan with results.",
        )
        _add(
            "Validate the migration and rollback plan before any cutover",
            "Without a tested rollback path, a failed migration could not be reversed. "
            "No migration or rollback plan was found in the retrieved evidence; that is "
            "NOT FOUND IN RETRIEVED EVIDENCE, not confirmation that none exists.",
            None, None, [],
            "rollback_validation",
            "An approved migration and rollback plan with tested recovery steps.",
        )

    if conflicts:
        unresolved = [
            conflict for conflict in conflicts
            if conflict.get("human_verification_required", True)
        ]
        resolved = [
            conflict for conflict in conflicts
            if not conflict.get("human_verification_required", True)
        ]
        owner, owner_evidence = evidence_authority.conflict_owner(conflicts)
        if unresolved:
            conflict_sources = sorted({
                source
                for conflict in unresolved
                for source in (conflict.get("sources") or [])
            })
            named = (
                f" ({', '.join(conflict_sources[:4])})" if conflict_sources else ""
            )
            _add(
                f"Reconcile the conflicting source documents{named} and confirm the "
                f"authoritative version with {owner or 'HR'}",
                "Contradictory records make affected impacts unverified until one authoritative "
                "version is established; the sources must not be merged or one silently "
                "preferred. No approval or version metadata establishes which source governs, "
                "so the conflict remains open for human verification.",
                owner, owner_evidence, [],
                "conflict_resolution",
                "A reconciled, owner-approved authoritative version of the conflicting documents.",
            )
        if resolved:
            preferred = sorted({
                str((conflict.get("authority_assessment") or {}).get("preferred_source"))
                for conflict in resolved
                if (conflict.get("authority_assessment") or {}).get("preferred_source")
            })
            _add(
                "Verify the approved source"
                + (f" ({', '.join(preferred[:4])})" if preferred else "")
                + f" with {owner or 'the HR/policy owner'} before applying the value",
                "Explicit approval and version metadata ranked the conflicting sources, but "
                "authority ranking does not approve the proposed change. Confirm the approved "
                "version and keep the other values on record.",
                owner, owner_evidence, [],
                "conflict_resolution",
                "The approved source, its version, and owner confirmation that it governs.",
            )

    if not is_vendor:
        contextual_ids = [
            impact["id"] for impact in impacts if impact.get("contextual")
        ]
        if contextual_ids:
            _add(
                "Confirm which employee and reporting relationship the proposed change affects",
                "The allocation register documents the project's existing reporting lines, "
                "but the scenario does not name the employee or the relationship being "
                "changed. The employee-level impact cannot be assessed until the proposed "
                "change is stated.",
                None, None, contextual_ids,
                "reporting_change_identification",
                "A change request naming the employee, their current reporting manager, and "
                "the proposed reporting manager.",
            )
        ranked = sorted(
            impacts,
            key=lambda impact: contribution_by_item.get(impact["id"], 0.0),
            reverse=True,
        )
        for impact in ranked:
            if impact.get("status") not in {"confirmed", "inferred"}:
                continue
            if impact.get("contextual"):
                continue
            owner, owner_evidence = None, None
            chunk = chunks_by_id.get(impact.get("chunk_id"))
            if chunk is not None and not _is_person_record(chunk):
                owner, owner_evidence = _owner_from_evidence(chunk)
            entity = impact["affected_item"]
            reason_text = impact.get("display_reason") or impact["reason"]
            if impact.get("link_basis") == "downstream_dependency":
                action, evidence_required = _downstream_action(
                    entity,
                    impact.get("dependency_category") or impact.get("item_category") or "other",
                )
                _add(
                    action,
                    f"{reason_text} The dependency is documented, but the required change to "
                    f"{entity.lower()} and its completion are not evidenced.",
                    owner, owner_evidence, [impact["id"]],
                    "downstream_dependency_validation",
                    evidence_required,
                )
            elif impact.get("impact_type") == "procedure":
                _add(
                    f"Confirm the changed steps, approvals, and records for '{entity}' and assign a process owner",
                    f"{reason_text} The process must be redesigned, approved, and tested "
                    "before the change takes effect.",
                    owner, owner_evidence, [impact["id"]],
                    "procedure_impact" if impact["status"] == "confirmed" else "procedure_validation",
                    f"An approved process design for {entity} naming the changed steps, "
                    "approvers, records, and effective date.",
                )
            elif impact["status"] == "confirmed":
                _add(
                    f"Confirm how '{entity}' is affected and assign a mitigation owner",
                    f"{reason_text} The team must confirm the affected deliverables and record "
                    "who owns the mitigation before the change proceeds.",
                    owner, owner_evidence, [impact["id"]],
                    "confirmed_impact",
                    f"A named mitigation owner, the affected deliverables for {entity}, and a documented mitigation plan.",
                )
            else:
                _add(
                    f"Verify whether '{entity}' is actually affected by the proposed change",
                    f"{reason_text} The relationship must be documented before it is treated as an operational impact.",
                    owner, owner_evidence, [impact["id"]],
                    "inferred_dependency",
                    f"Documented confirmation that {entity} is affected by the proposed change.",
                )

    if not actions:
        _add(
            "Request the records needed to complete the impact assessment",
            "The available evidence does not establish the affected entities, dependencies, or deadlines.",
            None, None, [],
            "evidence_request",
            "The missing records identified in the evidence gaps for this analysis.",
        )
    if len(actions) < 2:
        _add(
            "Assign an accountable owner and document the intended change",
            "No responsibility for this change is established in the retrieved evidence.",
            None, None, [],
            "ownership_assignment",
            "A named accountable owner and a documented change request.",
        )

    _add(
        "Obtain formal human approval before executing any change",
        "This analysis is advisory and does not authorize consequential actions.",
        "Authorized human approver", None, [],
        "approval_gate",
        "Recorded approval from the authorized human decision-maker.",
    )

    return actions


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
    contextual_count = sum(1 for impact in impacts if impact.get("contextual"))
    if contextual_count:
        limitations.append(
            f"The allocation register documents {contextual_count} existing reporting "
            "relationship entries for the named project. These describe the current "
            "organization only; the scenario does not state which relationship is "
            "proposed to change, so none of them is treated as a proposed change."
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
    potential = [impact["affected_item"] for impact in impacts if impact["status"] == "potential"]
    unresolved = [impact["affected_item"] for impact in impacts if impact["status"] == "unresolved"]
    if potential or unresolved:
        missing_items = potential + unresolved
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
        unresolved = [
            conflict for conflict in conflicts
            if conflict.get("human_verification_required", True)
        ]
        resolved = [
            conflict for conflict in conflicts
            if not conflict.get("human_verification_required", True)
        ]
        if unresolved:
            sources = sorted({
                source for conflict in unresolved for source in conflict["sources"]
            })
            limitations.append(
                "Conflicting evidence was found between " + " and ".join(sources[:4])
                + "; affected items drawing on those sources are unverified until resolved."
                + (
                    " Document authority could not be established from approval or "
                    "version metadata, so the conflict is preserved and human "
                    "verification is required."
                    if any(conflict.get("authority_assessment") for conflict in unresolved)
                    else ""
                )
            )
        if resolved:
            preferred = sorted({
                str((conflict.get("authority_assessment") or {}).get("preferred_source"))
                for conflict in resolved
                if (conflict.get("authority_assessment") or {}).get("preferred_source")
            })
            limitations.append(
                "Conflicting values were ranked by explicit approval and version metadata"
                + (f", preferring {_business_list(preferred, 4)}" if preferred else "")
                + ". Other values remain on record; this ranking does not approve the "
                "proposed change and still requires human confirmation."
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


def _first_sentence(text: str) -> str:
    sentences = _sentences(text or "")
    return sentences[0] if sentences else (text or "")


def _lower_first(text: str) -> str:
    text = (text or "").strip()
    return text[:1].lower() + text[1:] if text else text


def _business_list(items: list[str], limit: int = 4) -> str:
    values = list(dict.fromkeys(item for item in items if item))[:limit]
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    return ", ".join(values[:-1]) + " and " + values[-1]


def _reassignment_identity_missing(scenario: str, chunks: list[RetrievedChunk]) -> bool:
    return bool(
        _PERSON_REASSIGNMENT_RE.search(scenario or "")
        and not any(_record_identity_matches_scenario(chunk, scenario) for chunk in chunks)
    )


def _direct_answer_explanation(
    scenario: str,
    decision: dict,
    risk: dict,
    impacts: list[dict],
    actions: list[dict],
    chunks: list[RetrievedChunk],
) -> list[str]:
    """Explain the decision in business language using only retrieved evidence."""
    code = decision.get("recommendation_code") or "INSUFFICIENT EVIDENCE"
    contextual = [impact for impact in impacts if impact.get("contextual")]
    confirmed = [
        impact for impact in impacts
        if impact.get("status") == "confirmed" and not impact.get("contextual")
    ]
    unclear = [
        impact for impact in impacts
        if impact.get("status") in {"inferred", "potential", "unresolved"}
        and not impact.get("contextual")
    ]
    identity_missing = _reassignment_identity_missing(scenario, chunks)
    source_item, destination_item = _reassignment_route(scenario, impacts)
    unassessed = risk.get("unassessed_critical_factors") or []
    vendor = risk.get("vendor_context") or {}
    is_vendor = bool(vendor.get("is_vendor_change"))

    paragraphs = [
        decision.get("recommendation") or f"{code}. The available evidence determines this recommendation."
    ]

    if is_vendor:
        facts: list[str] = []
        vendor_label = vendor.get("vendor_name") or "the vendor"
        scope = vendor.get("service_scope")
        if scope:
            facts.append(
                f"The retrieved contract confirms that {vendor_label} provides {scope}."
            )
        else:
            facts.append(
                "The retrieved contract does not establish the vendor's service scope."
            )
        notice = vendor.get("notice_period") or {}
        if notice.get("status") == "VERIFIED":
            clause = f" ({notice['clause']})" if notice.get("clause") else ""
            facts.append(
                f"The contract states a {notice['duration']} notice period{clause}."
            )
        else:
            facts.append(
                "The exact notice period is NOT VERIFIED in the retrieved evidence."
            )
        if vendor.get("project_links"):
            facts.append(
                "Retrieved records link the vendor to "
                f"{_business_list(vendor['project_links'], 3)}, but do not prove those "
                "projects still consume the services."
            )
        evidence_paragraph = " ".join(facts)
    elif confirmed:
        evidence_paragraph = (
            "The available evidence directly establishes an impact on "
            f"{_business_list([impact['affected_item'] for impact in confirmed], 3)}."
        )
        known = _first_sentence(confirmed[0].get("what_is_known") or "")
        if known:
            evidence_paragraph += f" {known}"
    else:
        evidence_paragraph = (
            "No retrieved record directly establishes a business entity whose operations, "
            "deliverables, or obligations would change."
        )
    if identity_missing:
        evidence_paragraph += " The employee being transferred has not been identified."
        if source_item:
            allocation_summary, _ = _allocation_context(source_item, chunks)
            if allocation_summary:
                evidence_paragraph += (
                    f" {allocation_summary} Those records do not establish which employee is "
                    "the subject of the proposed transfer."
                )
    paragraphs.append(evidence_paragraph)

    if contextual:
        pairs = [
            f"{impact['affected_item']} reports to {impact['contextual_manager']}"
            for impact in contextual
            if impact.get("contextual_manager")
        ]
        context_text = (
            "The allocation register documents the project's existing reporting lines"
        )
        if pairs:
            unique_pairs = list(dict.fromkeys(pairs))
            context_text += ": " + "; ".join(unique_pairs[:8])
            if len(unique_pairs) > 8:
                context_text += f"; and {len(unique_pairs) - 8} more"
        context_text += (
            ". These are current relationships, not proposed changes. The scenario does "
            "not name the employee or reporting relationship being changed, so no "
            "employee-level impact is confirmed."
        )
        paragraphs.append(context_text)

    uncertainty: list[str] = []
    if is_vendor:
        potential = (vendor.get("operational_disruption") or {}).get(
            "potential_consequence"
        )
        if potential:
            uncertainty.append(f"Potential consequence, not confirmed: {potential}")
        if not vendor.get("project_links"):
            uncertainty.append(
                "No retrieved record ties active projects or workflows to the contracted "
                "services; this is NOT FOUND IN RETRIEVED EVIDENCE, not confirmation that "
                "no such dependency exists."
            )
        uncertainty.append(
            "No migration, rollback, or transition plan was found in the retrieved "
            "evidence; this is NOT FOUND IN RETRIEVED EVIDENCE, not confirmation that no "
            "plan exists."
        )
    if identity_missing:
        uncertainty.append(
            "Without the target employee, their current allocation, skills, and delivery "
            "commitments remain unverified, and the requirement of "
            f"{destination_item or 'the destination unit'} has not been established."
        )
    if unclear:
        uncertainty.append(
            "The effect on "
            f"{_business_list([impact['affected_item'] for impact in unclear], 4)} "
            "is unresolved because the retrieved evidence does not establish the relationship."
        )
    if unassessed:
        uncertainty.append(
            "The following risk factors could not be assessed: "
            f"{_business_list(unassessed, 4)}."
        )
    if risk.get("assessment_completeness") == "partial":
        coverage = round((risk.get("weight_coverage") or 0) * 100)
        uncertainty.append(
            f"The risk score is PARTIAL: it reflects only {coverage}% of the applicable "
            "factor weight and does not represent total business risk."
        )
    if risk.get("evidence_confidence") in {"LOW", "NOT ASSESSED"}:
        reason = re.sub(
            r"^evidence confidence is [a-z ]+ because\s+",
            "",
            (
                risk.get("evidence_confidence_reason")
                or "the retrieved evidence is incomplete."
            ).strip(),
            flags=re.IGNORECASE,
        ).rstrip(" .;")
        uncertainty.append(
            f"Evidence confidence is {risk.get('evidence_confidence')}: {reason}."
        )
    if uncertainty:
        paragraphs.append(" ".join(uncertainty))

    consequences = [
        impact.get("business_consequence")
        for impact in confirmed + unclear
        if impact.get("status") in {"confirmed", "potential"}
        and impact.get("business_consequence")
    ]
    if identity_missing and source_item:
        paragraphs.append(
            f"Moving an employee without verifying current commitments could reduce "
            f"{source_item}'s available capacity; the effect on "
            f"{destination_item or 'the destination unit'} also remains uncertain."
        )
    if consequences:
        paragraphs.append(" ".join(list(dict.fromkeys(consequences))[:3]))

    conditions = [
        _lower_first(action.get("action") or "")
        for action in actions
        if action.get("kind") != "approval_gate" and action.get("action")
    ][:4]
    if conditions:
        paragraphs.append(
            "Before approval, management must " + _business_list(conditions, 4) + "."
        )
    return paragraphs


def _executive_summary(
    scenario: str,
    decision: dict,
    risk: dict,
    impacts: list[dict],
    actions: list[dict],
    chunks: list[RetrievedChunk],
) -> dict:
    """A decision summary that adds consequences and conditions, not a repeat."""
    code = decision.get("recommendation_code") or "INSUFFICIENT EVIDENCE"
    contextual = [impact for impact in impacts if impact.get("contextual")]
    confirmed = [
        impact for impact in impacts
        if impact.get("status") == "confirmed" and not impact.get("contextual")
    ]
    pending = [
        impact for impact in impacts
        if impact.get("status") in {"inferred", "potential", "unresolved"}
        and not impact.get("contextual")
    ]
    identity_missing = _reassignment_identity_missing(scenario, chunks)
    source_item, destination_item = _reassignment_route(scenario, impacts)
    unassessed = risk.get("unassessed_critical_factors") or []
    vendor = risk.get("vendor_context") or {}
    is_vendor = bool(vendor.get("is_vendor_change"))
    display_score = risk.get("display_score")
    display_level = risk.get("display_level") or "NOT ASSESSED"
    score_text = (
        f"{display_score}/100" if display_score is not None else "not assessed"
    )

    scenario_text = _clip(scenario, 300).rstrip()
    if scenario_text and scenario_text[-1] not in ".!?":
        scenario_text += "."
    overall: list[str] = [f"The proposed change is: {scenario_text}"]
    if is_vendor:
        vendor_label = vendor.get("vendor_name") or "the vendor"
        scope = vendor.get("service_scope")
        if scope:
            overall.append(
                f"The retrieved contract confirms that {vendor_label} provides {scope}."
            )
        else:
            overall.append(
                "The retrieved contract does not establish the vendor's service scope."
            )
        notice = vendor.get("notice_period") or {}
        if notice.get("status") == "VERIFIED":
            overall.append(
                f"The contract states a {notice['duration']} notice period."
            )
        else:
            overall.append(
                "The exact notice period is NOT VERIFIED in the retrieved evidence."
            )
    elif confirmed:
        overall.append(
            "The retrieved records directly establish an effect on "
            f"{_business_list([impact['affected_item'] for impact in confirmed], 3)}."
        )
    else:
        overall.append(
            "No retrieved record directly establishes a business entity affected by the change."
        )
    if identity_missing:
        overall.append(
            "The employee being transferred has not been identified, so current allocations "
            f"on {source_item or 'the affected units'} and the requirements of "
            f"{destination_item or 'the destination unit'} cannot be confirmed."
        )
    if contextual:
        overall.append(
            f"The allocation register records the project's existing reporting hierarchy for "
            f"{len(contextual)} employee entr{'y' if len(contextual) == 1 else 'ies'}. Those "
            "are current relationships, not proposed changes; the scenario does not state "
            "which reporting relationship is proposed to change."
        )
    overall.append(f"The recommendation is {code}.")

    consequences = [
        impact.get("business_consequence")
        for impact in confirmed + pending
        if impact.get("status") in {"confirmed", "potential"}
        and impact.get("business_consequence")
    ]
    consequences = list(dict.fromkeys(consequences))[:5]
    if is_vendor:
        vendor_consequences: list[str] = []
        if vendor.get("service_scope"):
            vendor_consequences.append(
                f"Confirmed: the contract covers {vendor['service_scope']}."
            )
        potential = (vendor.get("operational_disruption") or {}).get(
            "potential_consequence"
        )
        if potential:
            vendor_consequences.append(f"Potential, not confirmed: {potential}")
        notice = vendor.get("notice_period") or {}
        if notice.get("status") != "VERIFIED":
            vendor_consequences.append(
                "Unknown: the exact notice period; NOT VERIFIED in the retrieved contract."
            )
        if not vendor.get("project_links"):
            vendor_consequences.append(
                "Unknown: which active projects and workflows depend on each service; "
                "NOT FOUND IN RETRIEVED EVIDENCE."
            )
        consequences = list(dict.fromkeys(vendor_consequences + consequences))[:5]
    if identity_missing and source_item:
        consequences.insert(
            0,
            f"Unverified current commitments could reduce {source_item}'s available "
            f"capacity, while the effect on {destination_item or 'the destination unit'} remains uncertain.",
        )
        consequences = consequences[:5]

    main_reason = _main_reason(decision, risk, impacts, scenario, chunks)
    risk_text = (
        f"Heuristic risk score {score_text}, band {display_level}. Evidence confidence "
        f"{risk.get('evidence_confidence') or 'NOT ASSESSED'}."
    )
    if risk.get("assessment_completeness") == "partial":
        coverage = round((risk.get("weight_coverage") or 0) * 100)
        risk_text += (
            f" This is a PARTIAL assessment covering {coverage}% of the applicable factor "
            "weight; it is not total business risk."
        )
    if risk.get("highest_contributing_factor"):
        risk_text += f" The largest assessed factor is {risk['highest_contributing_factor']}."
    if unassessed:
        risk_text += f" Not assessed: {_business_list(unassessed, 4)}."
        risk_text += (
            " The band reflects only the assessed factors and is not evidence that "
            "residual risk is low."
        )

    conditions = [
        action.get("action")
        for action in actions
        if action.get("kind") != "approval_gate" and action.get("action")
    ][:5]
    if not conditions:
        conditions = ["Review the evidence gaps and obtain recorded human approval before acting."]

    assessment_text = " ".join(overall)
    fallbacks = [
        risk_text,
        "The analysis is advisory: it does not establish feasibility or authorize any external action.",
        "Human approval is required before any change is executed.",
    ]
    assessment_text = _word_limited(assessment_text, fallbacks, minimum=100, maximum=180)

    return {
        "overall_assessment": assessment_text,
        "final_decision": code,
        "main_reason": main_reason,
        "business_consequences": consequences or [
            "No confirmed business consequence can be stated from the available evidence."
        ],
        "risk_assessment": risk_text,
        "conditions_before_approval": conditions,
        "management_conclusion": _management_conclusion(
            code, source_item, destination_item, identity_missing, unassessed, pending,
            vendor=vendor,
        ),
    }


def _main_reason(
    decision: dict,
    risk: dict,
    impacts: list[dict],
    scenario: str,
    chunks: list[RetrievedChunk],
) -> str:
    if _reassignment_identity_missing(scenario, chunks):
        return (
            "The employee being transferred has not been identified, so their allocation, "
            "skills, and delivery commitments cannot be verified."
        )
    vendor = risk.get("vendor_context") or {}
    if vendor.get("is_vendor_change"):
        gaps: list[str] = []
        notice = vendor.get("notice_period") or {}
        if notice.get("status") != "VERIFIED":
            gaps.append("the exact notice period is NOT VERIFIED")
        if vendor.get("dependencies_unverified") or not vendor.get("project_links"):
            gaps.append(
                "which active projects and workflows depend on the services is NOT FOUND "
                "IN RETRIEVED EVIDENCE"
            )
        gaps.append(
            "no replacement, migration, or rollback readiness was established"
        )
        return (
            "The contract service scope is confirmed, but " + "; ".join(gaps)
            + ". Operational disruption is a potential consequence, not a confirmed one."
        )
    if risk.get("conflicts_detected"):
        authority = risk.get("evidence_authority") or {}
        if authority.get("conflict_count") and not authority.get("human_verification_required"):
            preferred = authority.get("preferred_sources") or []
            return (
                "Explicit approval and version metadata rank the conflicting sources"
                + (f" (preferring {_business_list(preferred, 3)})" if preferred else "")
                + "; the affected relationship can be reviewed against that source, but the "
                "change still requires recorded human approval."
            )
        return "Authoritative sources disagree, so the affected relationship cannot be relied on until reconciled."
    unassessed = risk.get("unassessed_critical_factors") or []
    if unassessed:
        return f"Applicable risk factors could not be assessed: {_business_list(unassessed, 4)}."
    pending = [
        impact for impact in impacts
        if impact.get("status") in {"potential", "unresolved"}
    ]
    if pending:
        return (
            "The evidence does not establish the effect on "
            f"{_business_list([impact['affected_item'] for impact in pending], 3)}."
        )
    factors = [
        factor for factor in risk.get("risk_factors", [])
        if factor.get("applicable") and factor.get("assessment_status") == "assessed"
    ]
    if factors and decision.get("recommendation_code") == "DO NOT PROCEED":
        driver = max(factors, key=lambda factor: factor.get("contribution") or 0)
        return _first_sentence(driver.get("explanation") or "")
    recommendation = decision.get("recommendation") or ""
    sentences = _sentences(recommendation)
    return sentences[1] if len(sentences) > 1 else recommendation


def _management_conclusion(
    code: str,
    source_item: str | None,
    destination_item: str | None,
    identity_missing: bool,
    unassessed: list[str],
    pending: list[dict],
    vendor: dict | None = None,
) -> str:
    vendor = vendor or {}
    if code == "DEFER PENDING VALIDATION":
        if vendor.get("is_vendor_change"):
            vendor_label = vendor.get("vendor_name") or "the vendor"
            notice = vendor.get("notice_period") or {}
            notice_clause = (
                f"the contract's {notice['duration']} notice period"
                if notice.get("status") == "VERIFIED"
                else "the executed contract's notice period (NOT VERIFIED)"
            )
            return (
                f"Management should defer termination of {vendor_label} until the "
                "projects and workflows that depend on each service are mapped, "
                f"{notice_clause} is validated, and replacement, migration, and "
                "rollback readiness are tested and documented."
            )
        if identity_missing:
            return (
                "Management should defer the change until the target employee, current "
                f"commitments, the requirements of {destination_item or 'the destination unit'}, "
                "and both delivery timelines have been verified."
            )
        if unassessed:
            return (
                "Management should defer the change until the unassessed factors are "
                "validated and the evidence gaps are closed."
            )
        return (
            "Management should defer the change until the unresolved impacts are verified "
            "and the evidence gaps are closed."
        )
    if code == "DO NOT PROCEED":
        return (
            "Management should not proceed while the verified critical risk remains "
            "unmitigated."
        )
    if code == "PROCEED WITH MITIGATION":
        return (
            "Management may proceed only after the recommended mitigations and validations "
            "are documented and approved."
        )
    if code == "PROCEED":
        return (
            "Management may proceed under routine change management with recorded human "
            "approval."
        )
    return (
        "Management should not decide until the missing records are obtained and the "
        "affected entities are verified."
    )


def _key_risks(
    impacts: list[dict],
    risk: dict,
    decision: dict,
    resource_conflicts: dict,
    conflicts: list[dict],
    identity_missing: bool,
    source_item: str | None,
    destination_item: str | None,
) -> list[dict]:
    """Build the Key Risks / Missing Information list from analysis records.

    Every entry comes from a recorded evidence gap, unverified relationship, or
    conflicting source. Missing evidence is labelled as missing, never as a
    confirmed operational failure.
    """
    entries: list[dict] = []
    seen: set[str] = set()

    def add(category: str, item: str, reason: str, status: str = "unresolved",
            citation: dict | None = None, evidence_required: str | None = None) -> None:
        clean = (item or "").strip()
        if not clean or clean.lower() in seen:
            return
        seen.add(clean.lower())
        entries.append({
            "category": category,
            "item": clean,
            "reason": reason,
            "status": status,
            "citation": citation,
            "evidence_required": evidence_required,
        })

    for conflict in conflicts or []:
        sources = ", ".join(conflict.get("sources", []))
        assessment = conflict.get("authority_assessment") or {}
        readable = conflict.get("label")
        item = (
            f"Conflicting evidence about {readable}"
            if readable
            else "Conflicting evidence between retrieved sources"
        )
        description = conflict.get("description") or (
            f"{sources or 'Retrieved sources'} provide contradictory statements."
        )
        if not conflict.get("human_verification_required", True):
            preferred = assessment.get("preferred_source") or "the approved source"
            add(
                "conflicting",
                f"{item} was ranked by authority",
                f"{description} {preferred} is preferred from explicit approval and "
                "version metadata. Other values remain on record; the ranking does not "
                "approve the change.",
                "resolved_by_authority",
                evidence_required="Owner confirmation that the approved source governs.",
            )
            continue
        add(
            "conflicting",
            item,
            f"{description} No conclusion can rely on these statements until they "
            "are reconciled.",
            "unresolved",
            evidence_required="A reconciled, authoritative version of the conflicting records.",
        )

    for factor in risk.get("risk_factors", []):
        if not factor.get("applicable"):
            continue
        contribution = factor.get("contribution") or 0
        if factor.get("assessment_status") == "assessed":
            if factor.get("evidence_support") == "verified" and contribution > 0:
                add(
                    "confirmed",
                    f"{factor.get('name')} is evidence-backed",
                    factor.get("explanation"),
                    "confirmed",
                    (factor.get("citations") or [None])[0],
                )
            elif contribution > 0:
                # Partially supported factors still carry risk points; report
                # them as potential rather than dropping them from the list.
                add(
                    "potential",
                    f"{factor.get('name')} is only partially evidence-backed",
                    factor.get("explanation"),
                    "potential",
                    (factor.get("citations") or [None])[0],
                )
            continue
        missing = factor.get("missing_information") or [factor.get("explanation")]
        add(
            "missing",
            f"{factor.get('name')} could not be assessed",
            " ".join(str(value) for value in missing if value),
            "unresolved",
            (factor.get("citations") or [None])[0],
        )

    for impact in impacts:
        if impact.get("contextual"):
            # Recorded reporting lines are context for the analysis, not a
            # claim that the proposed change reaches that employee.
            continue
        citation = impact.get("citation") or impact.get("source_citation")
        explanation = impact.get("display_reason") or impact.get("reason")
        if impact.get("status") in {"inferred", "potential"}:
            add(
                "potential",
                f"{impact.get('affected_item')} may be affected ({impact.get('status')})",
                explanation,
                impact.get("status"),
                citation,
            )
        elif impact.get("status") == "unresolved":
            add(
                "missing",
                f"{impact.get('affected_item')} cannot be verified",
                explanation,
                "unresolved",
                citation,
            )

    impact_items = {
        str(impact.get("affected_item") or "").strip().lower()
        for impact in impacts
        if impact.get("affected_item")
    }
    factor_names = {
        str(factor.get("name") or "").strip().lower()
        for factor in risk.get("risk_factors", [])
        if factor.get("applicable")
    }
    for gap in decision.get("evidence_gaps", []):
        gap_item = str(gap.get("item") or "").strip().lower()
        # Every impact and risk factor is already listed above with its own
        # status and citation. Re-listing the same relationship as a separate
        # gap (or under a different phrasing) only inflates the report.
        if (
            gap_item in impact_items
            or gap_item in factor_names
            or gap_item == "resource capacity"
        ):
            continue
        add(
            "missing",
            f"{gap.get('item') or 'Evidence gap'}: {gap.get('reason') or 'information missing'}",
            "The decision cannot rely on this relationship until the gap is closed.",
            gap.get("status") or "unresolved",
            gap.get("citation"),
        )

    resource = resource_conflicts or {}
    if not identity_missing:
        for item in resource.get("missing_information", []):
            add(
                "missing",
                str(item),
                "Resource capacity or allocation evidence is incomplete.",
                "unresolved",
            )
    if resource.get("potentially_relevant_records"):
        add(
            "missing",
            "Employee allocation records are not matched to the proposed employee",
            "The retrieved allocation rows name other employees; none is established as the person in this change.",
            "unresolved",
        )

    if identity_missing:
        add(
            "missing",
            "The target employee's identity is unknown",
            "No retrieved record matches the scenario to a named employee or employee ID, so allocation, skill, and delivery effects cannot be assigned.",
            "unresolved",
            evidence_required="An approved reassignment request or employee record naming the person.",
        )
        add(
            "missing",
            "The employee's existing responsibilities are unverified",
            "Current role, active assignments, and non-project responsibilities are not established.",
            "unresolved",
            evidence_required="An authoritative allocation record and current responsibility list.",
        )
        add(
            "missing",
            f"The requirements of {destination_item or 'the destination unit'} are unverified",
            "The required role, skills, and expected allocation for the receiving unit are not documented.",
            "unresolved",
            evidence_required="The destination staffing plan or approved resource request.",
        )
        add(
            "missing",
            "Outstanding deliverables and deadlines for both assignments are not established",
            "Without milestone and deadline records, a delivery conflict cannot be ruled out or quantified.",
            "unresolved",
            evidence_required="Current project schedules and milestone records for both assignments.",
        )
        add(
            "missing",
            f"Replacement capacity on {source_item or 'the source assignment'} is unknown",
            "No approved backfill or coverage plan establishes who would absorb the departing employee's work.",
            "unresolved",
            evidence_required="A resource plan approved by the responsible manager.",
        )

    return entries


def _word_limited(
    text: str,
    fallbacks: list[str],
    minimum: int = 100,
    maximum: int = 180,
) -> str:
    words = text.split()
    for fallback in fallbacks:
        if len(words) >= minimum:
            break
        text = f"{text} {fallback}".strip()
        words = text.split()
    if len(words) > maximum:
        text = " ".join(words[:maximum]).rstrip(" ,;:.") + "."
    return text


def _decision_assessment(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    situation: str,
    essential_identity_missing: bool = False,
    scenario_text: str = "",
    risk: dict | None = None,
    vendor_name: str | None = None,
    vendor_service_scope: str | None = None,
    vendor_dependencies_unverified: bool = False,
    project_names: list[str] | None = None,
) -> dict:
    """Derive a direct decision from evidence and assessed risk, never from a score band.

    The five supported decisions are PROCEED, PROCEED WITH MITIGATION,
    DEFER PENDING VALIDATION, DO NOT PROCEED, and INSUFFICIENT EVIDENCE.
    A high score does not by itself block a change, and a low score does not by
    itself authorize one: unassessed factors and missing evidence defer the
    decision regardless of the numeric result.
    """
    risk = risk or {}
    vendor = risk.get("vendor_context") or {}
    is_vendor = bool(vendor.get("is_vendor_change"))
    factors = [factor for factor in risk.get("risk_factors", []) if factor.get("applicable")]
    assessed = [factor for factor in factors if factor.get("assessment_status") == "assessed"]
    unassessed = [factor for factor in factors if factor.get("assessment_status") != "assessed"]
    evidence_confidence = risk.get("evidence_confidence") or "NOT ASSESSED"
    authority_reasoning = _authority_reasoning(conflicts)
    genuine_conflicts = [
        conflict for conflict in conflicts
        if conflict.get("conflict_class", CONFLICT_CLASS_GENUINE)
        == CONFLICT_CLASS_GENUINE
    ]
    # Only genuine contradictions that the authority assessment could not
    # resolve block the decision. A conflict resolved by explicit approval and
    # version metadata still requires human confirmation, but it no longer
    # means the evidence is unusable.
    unresolved_conflicts = [
        conflict for conflict in genuine_conflicts
        if conflict.get("human_verification_required", True)
    ]

    confirmed = [
        item for item in impacts
        if item.get("status") == "confirmed" and not item.get("contextual")
    ]
    inferred = [
        item for item in impacts
        if item.get("status") == "inferred" and not item.get("contextual")
    ]
    pending = [
        item for item in impacts
        if item.get("status") in {"potential", "unresolved"} and not item.get("contextual")
    ]
    material_pending = [
        item for item in pending
        if item.get("impact_type") not in {"document", "evidence_source"}
    ]
    gaps = [
        {
            "item": item.get("affected_item"),
            "status": item.get("status"),
            "reason": item.get("display_reason") or item.get("reason"),
            "citation": item.get("citation") or item.get("source_citation"),
        }
        for item in (inferred + pending)
    ]
    for factor in unassessed:
        for missing in factor.get("missing_information", []):
            gaps.append({
                "item": factor["name"],
                "status": "unassessed",
                "reason": missing,
                "citation": factor.get("citations", [None])[0] if factor.get("citations") else None,
            })

    verified_critical = [
        factor for factor in assessed
        if factor.get("evidence_support") == "verified"
        and (factor.get("severity") or 0) >= 4
        and (factor.get("likelihood") or 0) >= 4
        and (factor.get("contribution") or 0) >= 8
    ]
    projects = [name for name in (project_names or []) if name]
    missing_summary = "; ".join(
        dict.fromkeys(item for factor in unassessed for item in factor.get("missing_information", []))
    )

    if essential_identity_missing:
        sufficiency = "LOW"
        outcome = "requires_verification"
        recommendation_code = "DEFER PENDING VALIDATION"
        if projects:
            consequence = (
                f"Reassigning them now could leave {projects[0]} understaffed"
                + (f" or delay {projects[1]}'s delivery." if len(projects) > 1 else " or delay its delivery.")
            )
        else:
            consequence = (
                "Reassigning them now could leave affected projects understaffed or delay "
                "their delivery."
            )
        recommendation = (
            "DEFER PENDING VALIDATION. The target employee has not been reliably identified, "
            "so their existing allocation, skills, responsibilities, and deadlines cannot be "
            f"confirmed. {consequence}"
        )
    elif is_vendor:
        sufficiency = "MEDIUM"
        outcome = "requires_verification"
        recommendation_code = "DEFER PENDING VALIDATION"
        vendor_label = vendor.get("vendor_name") or vendor_name or "the vendor"
        scope_label = vendor.get("service_scope") or vendor_service_scope or "contracted services"
        notice = vendor.get("notice_period") or {}
        if notice.get("status") == "VERIFIED":
            clause = f" ({notice['clause']})" if notice.get("clause") else ""
            notice_text = (
                f"The contract states a {notice['duration']} notice period{clause}. "
            )
        else:
            notice_text = "The exact notice period is NOT VERIFIED in the retrieved evidence. "
        potential = (
            vendor.get("operational_disruption") or {}
        ).get("potential_consequence") or (
            "Operational disruption is a potential consequence if dependent workflows "
            "are not transitioned before termination."
        )
        recommendation = (
            f"DEFER PENDING VALIDATION. The contract confirms that {vendor_label} provides "
            f"{scope_label}. {notice_text}The active projects and workflows that depend on "
            "those services, and the readiness of a replacement, have not been established. "
            f"{potential} Map project and workflow dependencies, validate the executed "
            "contract clauses, and confirm replacement, migration, and rollback readiness "
            "before setting a termination date."
        )
    elif situation == "missing" or (not confirmed and not inferred):
        sufficiency = "NOT ASSESSED"
        outcome = "insufficient_evidence"
        recommendation_code = "INSUFFICIENT EVIDENCE"
        recommendation = (
            "INSUFFICIENT EVIDENCE. No relevant records or evidence were found in the knowledge "
            "base to assess this proposed change. Further documentation is required before an "
            "impact assessment can be conducted."
        )
    elif unresolved_conflicts:
        sufficiency = "LOW"
        outcome = "conflicting_evidence"
        recommendation_code = "DEFER PENDING VALIDATION"
        topics = "; ".join(
            _conflict_subject(conflict) for conflict in unresolved_conflicts[:3]
        )
        recommendation = (
            f"DEFER PENDING VALIDATION. The retrieved sources conflict: {topics}. "
            "Reconcile the conflicting documentation before selecting or executing a change."
        )
        if authority_reasoning["unknown_authority_topics"]:
            recommendation += (
                " Document authority could not be established for "
                + ", ".join(authority_reasoning["unknown_authority_topics"][:3])
                + ", so the conflict is preserved for human verification."
            )
    elif unassessed:
        sufficiency = "LOW"
        outcome = "requires_verification"
        recommendation_code = "DEFER PENDING VALIDATION"
        names = ", ".join(factor["name"].lower() for factor in unassessed[:4])
        recommendation = (
            f"DEFER PENDING VALIDATION. {len(unassessed)} applicable risk factor(s) cannot be "
            f"assessed from the available records: {names}."
            + (f" Still missing: {missing_summary.rstrip('. ')}." if missing_summary else "")
            + " Validate these before deciding."
        )
    elif material_pending:
        sufficiency = "LOW"
        outcome = "requires_verification"
        recommendation_code = "DEFER PENDING VALIDATION"
        items = ", ".join(item.get("affected_item", "unresolved item") for item in material_pending[:3])
        recommendation = (
            f"DEFER PENDING VALIDATION. Evidence does not establish the impact on {items}. "
            "The affected relationships must be verified before the change is executed."
        )
    elif verified_critical:
        sufficiency = "HIGH"
        outcome = "critical_risk"
        recommendation_code = "DO NOT PROCEED"
        driver = verified_critical[0]
        recommendation = (
            "DO NOT PROCEED. Verified evidence establishes "
            f"{driver['name'].lower()} at severity {driver['severity']}/5 and likelihood "
            f"{driver['likelihood']}/5 ({driver['explanation'].rstrip('.')}). This exceeds "
            "acceptable change risk without fundamental modification."
        )
    elif not confirmed and not inferred:
        sufficiency = "NOT ASSESSED"
        outcome = "insufficient_evidence"
        recommendation_code = "INSUFFICIENT EVIDENCE"
        recommendation = (
            "INSUFFICIENT EVIDENCE. No relevant records or evidence were found in the knowledge "
            "base to assess this proposed change. Further documentation is required before an "
            "impact assessment can be conducted."
        )
    elif inferred or assumptions or evidence_confidence == "LOW":
        sufficiency = evidence_confidence if evidence_confidence in EVIDENCE_CONFIDENCE_LEVELS else "LOW"
        outcome = "supported_with_mitigation"
        recommendation_code = "PROCEED WITH MITIGATION"
        # The named driver must be the factor that actually contributes the
        # most score points, not the first assessed factor in listing order;
        # the unrounded value is what the score sums, so ties break the same
        # way the arithmetic does.
        driver = max(
            assessed,
            key=lambda factor: factor.get("contribution_unrounded") or 0.0,
            default=None,
        )
        driver_text = ""
        if driver and driver.get("contribution"):
            driver_text = (
                f" The largest assessed risk is {driver['name'].lower()} "
                f"({driver['contribution']:.1f}/100)."
            )
        validation = (
            " Inferred relationships and stated assumptions must be validated first."
            if inferred or assumptions else ""
        )
        recommendation = (
            "PROCEED WITH MITIGATION. The change is sufficiently understood, and the "
            "identified risks can be controlled with the recommended mitigations, backfills, "
            f"and transition safeguards.{driver_text}{validation}"
        )
    else:
        sufficiency = evidence_confidence if evidence_confidence in EVIDENCE_CONFIDENCE_LEVELS else "MEDIUM"
        outcome = "supported_for_review"
        recommendation_code = "PROCEED"
        evidence_items = ", ".join(item.get("affected_item", "affected item") for item in confirmed[:3])
        recommendation = (
            f"PROCEED. Evidence confirms the impact on {evidence_items or 'the affected items'}, "
            "no applicable factor is unassessed, and no unresolved dependency remains. "
            "Routine change management controls are sufficient."
        )

    if genuine_conflicts and not unresolved_conflicts and recommendation_code == "PROCEED":
        recommendation_code = "PROCEED WITH MITIGATION"
        outcome = "supported_with_mitigation"
        recommendation += (
            " Conflicting values were ranked by explicit approval and version metadata, "
            "but that ranking does not approve this change; confirm the approved source "
            "with its owner first."
        )

    return {
        "decision": recommendation_code,
        "recommendation_code": recommendation_code,
        "outcome": outcome,
        "evidence_sufficiency": sufficiency,
        # The decision must report the same displayed risk contract as the
        # report and comparison: never the internal placeholder score when no
        # factor was assessed.
        "risk_level": risk.get("display_level", risk.get("level")),
        "heuristic_risk_score": risk.get("display_score", risk.get("score")),
        "risk_assessment_completeness": risk.get("assessment_completeness", "complete"),
        "weight_coverage": risk.get("weight_coverage"),
        "evidence_confidence": evidence_confidence,
        "recommendation": recommendation,
        "unassessed_factors": [factor["name"] for factor in unassessed],
        "verified_findings": [
            {
                "item": item.get("affected_item"),
                "reason": item.get("reason"),
                "evidence": item.get("evidence"),
                "citation": item.get("citation") or item.get("source_citation"),
            }
            for item in confirmed
        ],
        "evidence_gaps": gaps,
        "scenario_assumptions_to_validate": [_clip(value, 240) for value in assumptions],
        "conflicts": conflicts,
        "authority_reasoning": authority_reasoning,
        "human_review_required": True,
        "feasibility_established": False,
    }


def _authority_reasoning(conflicts: list[dict]) -> dict:
    """Summarise how explicit source authority affected the decision.

    Authority ranking reports which source governs a conflict; it never
    approves the proposed change. A topic stays unresolved whenever approval or
    version metadata is missing, whenever the conflict is internal to one
    document, or whenever two approved sources cannot be separated by version.
    """
    # Only genuine contradictions reach the authority and decision sections.
    # Compatible or complementary statements are kept on record by the caller,
    # but they never count as conflicts or appear as unresolved topics.
    genuine_conflicts = [
        conflict for conflict in conflicts or []
        if conflict.get("conflict_class", CONFLICT_CLASS_GENUINE)
        == CONFLICT_CLASS_GENUINE
    ]
    unresolved: list[dict] = []
    resolved: list[dict] = []
    for conflict in genuine_conflicts:
        assessment = conflict.get("authority_assessment") or {}
        entry = {
            "conflict_id": conflict.get("conflict_id"),
            "canonical_conflict_id": conflict.get("canonical_conflict_id"),
            "conflict_class": conflict.get(
                "conflict_class", CONFLICT_CLASS_GENUINE
            ),
            "topic": conflict.get("topic"),
            "label": conflict.get("label"),
            "description": conflict.get("description"),
            "topic_key": conflict.get("topic_key"),
            "conflict_kind": conflict.get("conflict_kind"),
            "resolution_status": assessment.get(
                "resolution_status",
                conflict.get("resolution_status", "unresolved"),
            ),
            "authority_classes": assessment.get(
                "authority_classes", conflict.get("authority_classes") or []
            ),
            "preferred_source": assessment.get("preferred_source"),
            "preferred_version": assessment.get("preferred_version"),
            "human_verification_required": conflict.get(
                "human_verification_required", True
            ),
            "reason": assessment.get("reason"),
        }
        if conflict.get("human_verification_required", True):
            unresolved.append(entry)
        else:
            resolved.append(entry)
    return {
        "status": (
            "not_applicable" if not genuine_conflicts
            else "unresolved" if unresolved
            else "ranked_by_explicit_authority"
        ),
        "conflict_count": len(genuine_conflicts),
        "resolved_conflict_count": len(resolved),
        "unresolved_conflict_count": len(unresolved),
        "human_verification_required": bool(unresolved),
        "unknown_authority_topics": [
            _conflict_subject(entry) for entry in unresolved
            if "unknown" in (entry["authority_classes"] or [])
        ],
        "mixed_authority_topics": [
            _conflict_subject(entry) for entry in resolved
            if set(entry["authority_classes"] or []) - {"approved"}
        ],
        "resolved_topics": resolved,
        "unresolved_topics": unresolved,
        "note": (
            "Authority is derived from explicit status, approval, version, effective-date, "
            "revision-date, and owner metadata only. Recency and file names never confer "
            "authority, and ranking a source does not approve the proposed change."
        ),
    }


def _typed_relationship(item: dict, parent: dict | None, evidence_text: str) -> str:
    """Label an edge only from wording present in the supporting evidence."""
    text = (evidence_text or "").lower()
    item_kind = item.get("impact_type", "document")
    parent_kind = (parent or {}).get("impact_type")
    label = (item.get("affected_item") or "").lower()
    if item_kind == "project" and parent_kind == "team":
        return "allocated_to"
    if re.search(r"\ballocat(?:ed|ion)\b", text) and parent_kind == "team":
        return "allocated_to"
    if re.search(r"\b(provides?|supplies?|supplied)\b", text) and re.search(
        r"\b(vendor|supplier|provider|contract|agreement|licen[cs]e|subscription)\b", text
    ):
        return "provides"
    if re.search(
        r"\b(supports?|supported|depends?\s+on|relies?\s+on|dependent\s+on|"
        r"provided\s+to|provides?\s+to|uses?)\b",
        text,
    ):
        return "depends_on"
    if re.search(r"\b(deadline|due\s+date|milestone)\b", label + " " + text) and re.search(
        r"\d{4}-\d{2}-\d{2}|\b(by|before|due)\b", text
    ):
        return "has_deadline"
    return "affects"


def _impact_visuals(
    scenario: str,
    impacts: list[dict],
    potentially_relevant_records: list[dict] | None = None,
) -> tuple[dict, dict]:
    """Create graph and tree views from the exact same verified impact records.

    Only relationships the evidence states are drawn. Unsupported, potential and
    unresolved items remain isolated nodes so the graph never implies a
    dependency that retrieval did not establish. Evidence is represented as its
    own node type, linked to the impact it supports.
    """
    root_id = "change:proposed"
    nodes = [{
        "id": root_id,
        "label": _clip(scenario, 100),
        "kind": "proposed_change",
        "status": "scenario",
        "classification": "scenario",
    }]
    edges = []
    by_name = {item["affected_item"].lower(): item for item in impacts}
    evidence_nodes: dict[str, str] = {}

    def edge_style(status: str) -> str:
        return {
            "confirmed": "solid",
            "inferred": "dashed",
            "potential": "dotted",
        }.get(status, "unresolved")

    for item in impacts:
        kind = item.get("impact_type", "document")
        status = item.get("status", "unresolved")
        supported = bool(item.get("relationship_supported"))
        contextual = bool(item.get("contextual"))
        nodes.append({
            "id": item["id"],
            "label": item["affected_item"],
            "kind": kind,
            "status": status,
            "classification": status,
            "related_to": item.get("related_to"),
            "reason": item.get("reason"),
            "evidence": item.get("evidence"),
            "citation": item.get("citation"),
            "relationship_supported": supported,
            "contextual": contextual,
            "contextual_relationship": item.get("contextual_relationship"),
        })
        if not supported:
            # The register states the existing employee-to-manager line. That
            # source relationship is drawn as existing context; it is not an
            # edge from the proposed change to the employee.
            manager = item.get("contextual_manager")
            parent = by_name.get((manager or "").lower())
            if contextual and parent is not None:
                edges.append({
                    "id": f"EDGE-{item['id']}-REPORTS",
                    "source": item["id"],
                    "target": parent["id"],
                    "status": status,
                    "relationship": "reports_to",
                    "relationship_type": "reports_to",
                    "line_style": "dotted",
                    "citation": item.get("citation"),
                    "explanation": (
                        "Existing reporting relationship recorded in the allocation "
                        "register; not a proposed change."
                    ),
                    "evidence": item.get("evidence"),
                    "confidence": item.get("confidence", "medium"),
                    "contextual": True,
                })
            continue
        parent = by_name.get((item.get("related_to") or "").lower())
        source_id = parent["id"] if parent else root_id
        relation = _typed_relationship(item, parent, item.get("evidence") or "")
        edges.append({
            "id": f"EDGE-{item['id']}",
            "source": source_id,
            "target": item["id"],
            "status": status,
            "relationship": relation,
            "relationship_type": relation,
            "line_style": edge_style(status),
            "citation": item.get("citation"),
            "explanation": item.get("reason"),
            "evidence": item.get("evidence"),
            "confidence": item.get("confidence", "medium"),
        })

        citation = item.get("citation")
        if citation and citation.get("id"):
            evidence_id = f"evidence:{citation['id']}"
            if evidence_id not in evidence_nodes:
                evidence_nodes[evidence_id] = citation.get("documentName") or citation.get("filename") or "Evidence"
                nodes.append({
                    "id": evidence_id,
                    "label": evidence_nodes[evidence_id],
                    "kind": "evidence",
                    "status": "evidence",
                    "classification": "verified" if status == "confirmed" else "partial",
                    "reason": "Retrieved source cited by this impact.",
                    "evidence": item.get("evidence"),
                    "citation": citation,
                    "relationship_supported": True,
                })
            edges.append({
                "id": f"EDGE-{item['id']}-SUPPORT",
                "source": item["id"],
                "target": evidence_id,
                "status": status,
                "relationship": "supported_by",
                "relationship_type": "supported_by",
                "line_style": edge_style(status),
                "citation": citation,
                "explanation": item.get("reason"),
                "evidence": item.get("evidence"),
                "confidence": item.get("confidence", "medium"),
            })

    for index, record in enumerate(potentially_relevant_records or []):
        employee = record.get("employee_id") or record.get("employee_name") or "Unidentified employee"
        project = record.get("project") or "project not specified"
        nodes.append({
            "id": f"allocation-context-{index + 1}",
            "label": f"{employee} · {project} allocation",
            "kind": "allocation_record",
            "status": "unverified",
            "classification": "unresolved",
            "reason": "Potentially relevant allocation record only; target employee identity is not established.",
            "evidence": record.get("evidence"),
            "citation": record.get("citation"),
            "relationship_supported": False,
        })

    direct = [item for item in impacts if item.get("relationship_supported") and not item.get("related_to")]
    secondary = [item for item in impacts if item.get("relationship_supported") and item.get("related_to")]
    contextual_items = [item for item in impacts if item.get("contextual")]
    tree = {
        "root": {"id": root_id, "label": _clip(scenario, 100)},
        "direct_impacts": direct,
        "secondary_impacts": secondary,
        "existing_reporting_context": contextual_items,
        "potential_downstream_impacts": [
            item for item in impacts
            if not item.get("contextual")
            and (
                not item.get("relationship_supported")
                or item.get("status") in {"potential", "unresolved"}
            )
        ],
        "unresolved_relationships": [
            item for item in impacts
            if not item.get("contextual") and not item.get("relationship_supported")
        ],
        "note": "Each branch is drawn from the impact map; no additional relationship is inferred for display.",
    }

    verified_edge_count = len([
        edge for edge in edges
        if edge["status"] == "confirmed" and edge["relationship"] != "supported_by"
    ])
    context_edge_count = len([
        edge for edge in edges if edge.get("contextual")
    ])
    impact_edges = [edge for edge in edges if edge["relationship"] != "supported_by"]
    evidence_edges = [edge for edge in edges if edge["relationship"] == "supported_by"]
    node_counts_by_kind: dict[str, int] = {}
    for node in nodes:
        node_counts_by_kind[node["kind"]] = node_counts_by_kind.get(node["kind"], 0) + 1
    edge_counts_by_relationship: dict[str, int] = {}
    for edge in edges:
        relationship = edge["relationship"]
        edge_counts_by_relationship[relationship] = (
            edge_counts_by_relationship.get(relationship, 0) + 1
        )
    # Verified, inferred, possible and unresolved are distinct counts; they are
    # not collapsed into one "inferred" bucket.
    edge_status_counts: dict[str, int] = {}
    for edge in impact_edges:
        status = edge.get("status") or "unresolved"
        edge_status_counts[status] = edge_status_counts.get(status, 0) + 1
    empty_message = (
        None if edges
        else "No verified dependency relationships found in the available evidence."
    )

    graph = {
        "nodes": nodes,
        "edges": edges,
        # Counts are computed from the same arrays the UI renders, so the
        # displayed totals always equal the underlying graph data.
        "node_count": len(nodes),
        "edge_count": len(edges),
        "impact_edge_count": len(impact_edges),
        "evidence_edge_count": len(evidence_edges),
        "node_counts_by_kind": dict(sorted(node_counts_by_kind.items())),
        "edge_counts_by_relationship": dict(
            sorted(edge_counts_by_relationship.items())
        ),
        "verified_edge_count": verified_edge_count,
        "context_edge_count": context_edge_count,
        "edge_status_counts": dict(sorted(edge_status_counts.items())),
        "count_note": (
            "Counts are derived from the nodes and edges below. Total edges "
            "include evidence-support links; verified relationships exclude them."
        ),
        "empty_message": empty_message,
    }
    return graph, tree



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
    # Role words such as "employee" identify the subject of the change, not a
    # business entity whose impact can be assessed. Source filenames are
    # referenced evidence, not affected entities; both stay out of the
    # reported business-entity list while remaining available for retrieval.
    # Extraction descriptions are split into their concrete names and codes so
    # phrase matching runs against the entity, not the description of it.
    elements.entities = _normalize_scenario_entities(elements.entities, scenario)
    extracted_business_entities = [
        entity for entity in elements.entities if not _looks_like_source_filename(entity)
    ]
    extraction_ms = (time.perf_counter() - t_extract) * 1000.0

    t_retrieval = time.perf_counter()
    change_terms = _content_terms(elements.changes)
    queries = _build_queries(scenario or " ".join(elements.changes), elements)
    chunks, executed_queries, retrieval_error = _retrieve_evidence(
        queries,
        collection_id,
        change_terms=change_terms,
        scenario=scenario,
    )
    retrieval_ms = (time.perf_counter() - t_retrieval) * 1000.0

    # Conflicts and the evidence situation are scoped to the chunks that are
    # actually relevant to this change — a disagreement between two unrelated
    # documents elsewhere in the corpus must not poison this analysis.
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
    authority_assessments = evidence_authority.assess_conflicts(conflicts, chunks)
    authority_summary = evidence_authority.build_authority_summary(
        chunks, conflicts, authority_assessments
    )
    authority_by_source = evidence_authority.authority_by_source(chunks)
    impacts, conflict_topics = build_impact_map(
        elements,
        chunks,
        conflicts=conflicts,
        scenario=scenario,
        authority_assessments=authority_assessments,
    )
    business_impacts = [impact for impact in impacts if impact.get("item_kind") != "evidence_source"]
    evidence_sources = [impact for impact in impacts if impact.get("item_kind") == "evidence_source"]
    resource_conflicts = _resource_conflict_analysis(scenario, chunks)
    risk = score_risk(
        impacts,
        conflict_topics,
        elements.assumptions,
        scenario_text=scenario,
        chunks=chunks,
        resource_conflicts=resource_conflicts,
        change_statements=elements.changes,
    )
    risk["evidence_authority"] = {
        **_conflict_authority_context(conflict_topics),
        "source_count": authority_summary["source_count"],
        "authority_class_counts": authority_summary["authority_class_counts"],
        "conflicting_sources": authority_summary["conflicting_sources"],
        "authority_established": authority_summary["authority_established"],
        "human_verification_required": authority_summary["human_verification_required"],
    }
    risk["authority_note"] = authority_summary["note"]
    essential_identity_missing = bool(
        _PERSON_REASSIGNMENT_RE.search(scenario)
        and not any(_record_identity_matches_scenario(chunk, scenario) for chunk in chunks)
    )
    risk["evidence_confidence_assessment"] = risk["evidence_confidence_dimensions"]
    contribution_by_item = {
        entry["impact_id"]: entry["score_points"] for entry in risk["contributions"]
    }
    actions = build_actions(
        business_impacts, conflict_topics, elements.assumptions,
        contribution_by_item, chunks, scenario_text=scenario,
    )

    # Attach the assumptions each impact actually relies on: potential
    # impacts inherit them all (no evidence settles anything), evidence-backed
    # impacts inherit only assumptions sharing terms with their evidence.
    assumption_terms = _content_terms(elements.assumptions)
    for impact in business_impacts:
        if impact["status"] in {"potential", "unresolved"}:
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

    chunks_by_id = {chunk.id: chunk for chunk in chunks}
    for impact in business_impacts:
        _enrich_impact_explanation(
            impact, scenario, chunks, chunks_by_id, essential_identity_missing
        )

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
    vendor_context = risk.get("vendor_context", {})
    decision_assessment = _decision_assessment(
        business_impacts, conflict_topics, elements.assumptions, situation,
        essential_identity_missing=essential_identity_missing,
        scenario_text=scenario,
        risk=risk,
        vendor_name=vendor_context.get("vendor_name"),
        vendor_service_scope=vendor_context.get("service_scope"),
        vendor_dependencies_unverified=bool(vendor_context.get("dependencies_unverified")),
        project_names=[
            impact["affected_item"] for impact in business_impacts
            if impact.get("impact_type") == "project"
        ],
    )
    if resource_conflicts.get("status") in {"POTENTIAL CONFLICT", "UNABLE TO DETERMINE"}:
        if decision_assessment["recommendation_code"] == "PROCEED":
            decision_assessment["recommendation_code"] = "PROCEED WITH MITIGATION"
            decision_assessment["decision"] = "PROCEED WITH MITIGATION"
            decision_assessment["outcome"] = "supported_with_mitigation"
        decision_assessment["recommendation"] += (
            " Resource capacity must also be verified from complete allocation records."
        )
        existing_gaps = {
            (gap.get("item"), gap.get("reason")) for gap in decision_assessment["evidence_gaps"]
        }
        for missing in resource_conflicts.get("missing_information", []):
            gap = {
                "item": "resource capacity",
                "status": "unresolved",
                "reason": missing,
                "citation": None,
            }
            if (gap["item"], gap["reason"]) not in existing_gaps:
                decision_assessment["evidence_gaps"].append(gap)

    source_item, destination_item = _reassignment_route(scenario, business_impacts)
    key_risks = _key_risks(
        business_impacts,
        risk,
        decision_assessment,
        resource_conflicts,
        conflict_topics,
        essential_identity_missing,
        source_item,
        destination_item,
    )

    for impact in impacts:
        source = _source_basename(str(
            (impact.get("citation") or {}).get("documentName")
            or impact.get("source_file")
            or ""
        ))
        record = authority_by_source.get(source)
        if record:
            impact["source_authority"] = {
                "classification": record.get("classification"),
                "authority_rank": record.get("authority_rank"),
                "document_status": record.get("document_status"),
                "approval_status": record.get("approval_status"),
                "version": record.get("version"),
                "effective_date": record.get("effective_date"),
                "effective_state": record.get("effective_state"),
                "revision_date": record.get("revision_date"),
                "owner": record.get("owner"),
                "approved_by": record.get("approved_by"),
                "reasons": record.get("reasons") or [],
            }

    citation_details = []
    for chunk in chunks:
        detail = detail_from_chunk(chunk)
        detail["path"] = _source_basename(str(detail.get("filename") or ""))
        authority = evidence_authority.source_authority_for_citation(
            detail, authority_by_source
        )
        if authority:
            detail["authority"] = authority
        citation_details.append(detail)
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    impact_table = [
        {
            "id": impact["id"],
            "affected_item": impact["affected_item"],
            "item_kind": impact.get("item_kind", "business_entity"),
            "source_type": impact.get("source_type"),
            "reason": impact["reason"],
            "display_reason": impact.get("display_reason") or impact["reason"],
            "what_is_known": impact.get("what_is_known"),
            "what_this_means": impact.get("what_this_means"),
            "business_consequence": impact.get("business_consequence"),
            "missing_information": impact.get("missing_information", []),
            "supporting_sources": impact.get("supporting_sources", []),
            "evidence_status": impact.get("evidence_status") or impact["status"].upper(),
            "evidence_excerpt": impact.get("evidence_excerpt"),
            "evidence": impact["evidence"],
            "source_citation": impact["citation"],
            "impact_type": impact["impact_type"],
            "status": impact["status"],
            "confidence": impact["confidence"],
            "unresolved_assumptions": impact["unresolved_assumptions"],
        }
        for impact in business_impacts
    ]
    dependency_graph, impact_propagation_tree = _impact_visuals(
        scenario,
        business_impacts,
        resource_conflicts.get("potentially_relevant_records", []),
    )
    direct_answer = {
        "decision": decision_assessment.get("recommendation_code"),
        "explanation": _direct_answer_explanation(
            scenario, decision_assessment, risk, business_impacts, actions, chunks
        ),
        "human_approval_required": True,
    }
    executive_summary = _executive_summary(
        scenario, decision_assessment, risk, business_impacts, actions, chunks
    )
    factor_counts = risk.get("factor_counts", {})
    conflict_class_counts: dict[str, int] = {}
    for conflict in conflict_topics:
        conflict_class = conflict.get("conflict_class", CONFLICT_CLASS_GENUINE)
        conflict_class_counts[conflict_class] = (
            conflict_class_counts.get(conflict_class, 0) + 1
        )
    analysis_id = f"CIA-{uuid.uuid4().hex[:10]}"
    diagnostics = {
        "service": __name__,
        "contract_version": CIA_CONTRACT_VERSION,
        "risk_engine": "score_risk.evaluate_risk_factors",
        "risk_model_version": RISK_MODEL_VERSION,
        "risk_formula": risk.get("formula"),
        "risk_score_raw": risk.get("score"),
        "risk_score_unrounded": risk.get("unrounded_score"),
        "risk_score_display_note": risk.get("score_display_note"),
        "risk_score_display": risk.get("display_score"),
        "risk_level_display": risk.get("display_level"),
        "vendor_disruption_status": (
            risk.get("vendor_context", {}).get("operational_disruption", {}).get("status")
        ),
        "notice_period_status": (
            (risk.get("vendor_context", {}).get("notice_period") or {}).get("status")
        ),
        "risk_assessment_status": risk.get("assessment_status"),
        "risk_assessment_completeness": risk.get("assessment_completeness"),
        "applicable_factor_count": factor_counts.get("applicable", 0),
        "assessed_factor_count": factor_counts.get("assessed", 0),
        "weight_coverage": risk.get("weight_coverage"),
        "business_impact_count": len(business_impacts),
        "evidence_source_count": len(evidence_sources),
        "entity_extraction_source": elements.source,
        "executive_summary_present": bool(executive_summary.get("overall_assessment")),
        "key_risk_count": len(key_risks),
        "conflict_count": len(conflict_topics),
        "genuine_conflict_count": conflict_class_counts.get(
            CONFLICT_CLASS_GENUINE, 0
        ),
        "conflict_class_counts": conflict_class_counts,
        "graph_node_count": dependency_graph.get("node_count"),
        "graph_edge_count": dependency_graph.get("edge_count"),
        "graph_verified_edge_count": dependency_graph.get("verified_edge_count"),
    }
    logger.info("change_impact_analysis_completed", extra={
        "analysis_id": analysis_id,
        "contract_version": CIA_CONTRACT_VERSION,
        "risk_model_version": RISK_MODEL_VERSION,
        "risk_score_display": diagnostics["risk_score_display"],
        "risk_level_display": diagnostics["risk_level_display"],
        "risk_assessment_completeness": diagnostics["risk_assessment_completeness"],
        "applicable_factor_count": diagnostics["applicable_factor_count"],
        "assessed_factor_count": diagnostics["assessed_factor_count"],
        "business_impact_count": diagnostics["business_impact_count"],
        "evidence_source_count": diagnostics["evidence_source_count"],
    })

    return {
        "analysis_id": analysis_id,
        "created_at": _now_iso(),
        "scenario": scenario,
        "inputs": {
            "document_diff_provided": bool(current_document and proposed_document),
            "explicit_changes_from_diff": diff_changes,
        },
        "extracted": {
            "changes": elements.changes,
            "assumptions": elements.assumptions,
            "affected_entities": extracted_business_entities,
            "constraints": elements.constraints,
            "source": elements.source,
        },
        "evidence": {
            "situation": situation,
            "queries": executed_queries,
            "retrieved_chunk_count": len(chunks),
            "conflicts": conflict_topics,
        },
        "evidence_authority": authority_summary,
        "impact_map": impacts,
        "business_impacts": business_impacts,
        "evidence_sources": evidence_sources,
        "impact_table": impact_table,
        "resource_conflicts": resource_conflicts,
        "missing_information": list(dict.fromkeys(
            resource_conflicts.get("missing_information", [])
            + [gap["reason"] for gap in decision_assessment.get("evidence_gaps", []) if gap.get("reason")]
        )),
        "key_risks": key_risks,
        "diagnostics": diagnostics,
        "dependency_graph": dependency_graph,
        "impact_propagation_tree": impact_propagation_tree,
        "risk_assessment": risk,
        "action_checklist": actions,
        "decision_assessment": decision_assessment,
        "direct_answer": direct_answer,
        "executive_summary": executive_summary,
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
    risk = analysis["risk_assessment"]
    assessment = analysis.get("decision_assessment", {})
    return {
        "risk_score": risk["score"],
        "risk_score_display": risk.get("display_score", risk["score"]),
        "risk_score_assessable": risk.get("score_assessable", True),
        "risk_level": risk["level"],
        "risk_level_display": risk.get("display_level", risk["level"]),
        "risk_assessment_completeness": risk.get("assessment_completeness", "complete"),
        "partial_assessment": risk.get("assessment_completeness") == "partial",
        "weight_coverage": risk.get("weight_coverage"),
        "impact_count": len(impacts),
        "status_counts": {
            status: sum(1 for impact in impacts if impact["status"] == status)
            for status in IMPACT_CLASSIFICATIONS
        },
        "top_items": [impact["affected_item"] for impact in impacts[:5]],
        # Sorted so repeat analyses serialize identically: a set's iteration
        # order varies between runs with string-hash randomization.
        "affected_items": sorted(
            {impact["affected_item"].lower() for impact in impacts}
        ),
        "limitations_count": len(analysis["limitations"]),
        "evidence_sufficiency": assessment.get("evidence_sufficiency", "unavailable"),
        "evidence_confidence": risk.get("evidence_confidence"),
        "decision_outcome": assessment.get("outcome", "unavailable"),
        "recommendation_code": assessment.get("recommendation_code"),
        "explicit_changes": analysis.get("extracted", {}).get("changes", []),
        "document_diff_provided": bool(
            analysis.get("inputs", {}).get("document_diff_provided")
        ),
        "risk_factors": {
            factor["factor_key"]: {
                "name": factor["name"],
                "assessment_status": factor["assessment_status"],
                "evidence_support": factor["evidence_support"],
                "severity": factor["severity"],
                "likelihood": factor["likelihood"],
                "contribution": factor["contribution"],
                "normalized_weight": factor["normalized_weight"],
            }
            for factor in risk.get("risk_factors", [])
            if factor.get("applicable")
        },
    }


def _comparison_factor_deltas(current: dict, alternative: dict) -> list[dict]:
    """Diff factor contributions without treating missing assessments as equal."""
    current_factors = current.get("risk_factors", {})
    alternative_factors = alternative.get("risk_factors", {})
    ordered_keys = list(RISK_FACTOR_DEFAULTS) + [
        key for key in set(current_factors) | set(alternative_factors)
        if key not in RISK_FACTOR_DEFAULTS
    ]
    deltas = []
    for key in ordered_keys:
        now = current_factors.get(key)
        then = alternative_factors.get(key)
        if now is None and then is None:
            continue
        now_assessed = bool(now and now.get("assessment_status") == "assessed")
        then_assessed = bool(then and then.get("assessment_status") == "assessed")
        if now_assessed and then_assessed:
            delta = round(then["contribution"] - now["contribution"], 2)
            change = "increased" if delta > 0 else "decreased" if delta < 0 else "unchanged"
        elif now is None or then is None:
            # The factor does not apply to one scenario; a missing factor is not
            # a zero, so no numeric delta is reported.
            delta = None
            change = "not_applicable"
        else:
            delta = None
            change = "not_assessable"
        deltas.append({
            "factor_key": key,
            "factor": (then or now)["name"],
            "current_status": now["assessment_status"] if now else "not_applicable",
            "alternative_status": then["assessment_status"] if then else "not_applicable",
            "current_contribution": now["contribution"] if now_assessed else None,
            "alternative_contribution": then["contribution"] if then_assessed else None,
            "delta": delta,
            "change": change,
        })
    return deltas


def _recommendation_change_reason(
    current: dict, alternative: dict, factor_deltas: list[dict],
    new_impacts: list[str], resolved_impacts: list[str],
) -> str:
    current_code = current.get("recommendation_code") or "UNAVAILABLE"
    alternative_code = alternative.get("recommendation_code") or "UNAVAILABLE"
    if current_code == alternative_code:
        return (
            f"Recommendation unchanged: both scenarios resolve to {current_code}. "
            "Risk differences do not alter the evidence-based decision."
        )
    reasons = []
    confidence_now = current.get("evidence_confidence")
    confidence_then = alternative.get("evidence_confidence")
    if confidence_now != confidence_then:
        reasons.append(
            f"evidence confidence changes from {confidence_now or 'not assessed'} "
            f"to {confidence_then or 'not assessed'}"
        )
    increased = [item["factor"] for item in factor_deltas if item["change"] == "increased"]
    decreased = [item["factor"] for item in factor_deltas if item["change"] == "decreased"]
    unassessable = [
        item["factor"] for item in factor_deltas
        if item["change"] == "not_assessable"
    ]
    if increased:
        reasons.append(f"{', '.join(increased)} risk increases")
    if decreased:
        reasons.append(f"{', '.join(decreased)} risk decreases")
    if unassessable:
        reasons.append(
            f"{', '.join(unassessable)} cannot be compared because the evidence does not "
            "assess it in both scenarios"
        )
    if new_impacts:
        reasons.append(f"the alternative introduces impacts on {', '.join(new_impacts[:3])}")
    if resolved_impacts:
        reasons.append(f"the alternative removes impacts on {', '.join(resolved_impacts[:3])}")
    if not reasons:
        reasons.append("the assessed evidence differs between the scenarios")
    return (
        f"Recommendation changes from {current_code} to {alternative_code} because "
        + "; ".join(reasons) + "."
    )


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

    current_items = set(scenarios[0]["summary"]["affected_items"])
    current_changes = {
        str(change).strip().casefold()
        for change in scenarios[0]["summary"].get("explicit_changes", [])
    }
    deltas = []
    for scenario in scenarios[1:]:
        items = set(scenario["summary"]["affected_items"])
        new_impacts = sorted(items - current_items)
        resolved_impacts = sorted(current_items - items)
        factor_deltas = _comparison_factor_deltas(
            scenarios[0]["summary"], scenario["summary"]
        )
        alternative_changes = {
            str(change).strip().casefold()
            for change in scenario["summary"].get("explicit_changes", [])
        }
        baseline_assessable = scenarios[0]["summary"].get("risk_score_assessable", True)
        scenario_assessable = scenario["summary"].get("risk_score_assessable", True)
        deltas.append(
            {
                "label": scenario["label"],
                # A delta against an unassessed scenario would imply a numeric
                # comparison the evidence does not support.
                "risk_score_delta": (
                    round(
                        scenario["summary"]["risk_score"]
                        - scenarios[0]["summary"]["risk_score"],
                        4,
                    )
                    if baseline_assessable and scenario_assessable
                    else None
                ),
                "risk_score_delta_assessable": baseline_assessable and scenario_assessable,
                "new_impacts": new_impacts,
                "resolved_impacts": resolved_impacts,
                "confirmed_count_delta": (
                    scenario["summary"]["status_counts"]["confirmed"]
                    - scenarios[0]["summary"]["status_counts"]["confirmed"]
                ),
                "evidence_confidence_change": {
                    "current": scenarios[0]["summary"].get("evidence_confidence"),
                    "alternative": scenario["summary"].get("evidence_confidence"),
                },
                "recommendation_change": {
                    "current": scenarios[0]["summary"].get("recommendation_code"),
                    "alternative": scenario["summary"].get("recommendation_code"),
                    "reason": _recommendation_change_reason(
                        scenarios[0]["summary"], scenario["summary"],
                        factor_deltas, new_impacts, resolved_impacts,
                    ),
                },
                "factor_deltas": factor_deltas,
                "content_changes": sorted(alternative_changes - current_changes),
                "document_diff_provided": scenario["summary"].get("document_diff_provided"),
            }
        )

    ranking = sorted(
        scenarios,
        # Unassessable scenarios carry no evidence-based risk level, so they
        # must never be presented as the lowest-risk option.
        key=lambda scenario: (
            0 if scenario["summary"].get("risk_score_assessable", True) else 1,
            scenario["summary"]["risk_score"],
        ),
    )
    unassessed_in_ranking = [
        scenario["label"]
        for scenario in ranking
        if not scenario["summary"].get("risk_score_assessable", True)
    ]
    ranking_note = "Ordered by risk score ascending; scores are heuristic, not probabilities."
    if unassessed_in_ranking:
        ranking_note += (
            f" {', '.join(unassessed_in_ranking)} could not be assessed and "
            f"{'is' if len(unassessed_in_ranking) == 1 else 'are'} listed last, "
            "not as lower risk."
        )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "comparison_id": f"CIC-{uuid.uuid4().hex[:10]}",
        "created_at": _now_iso(),
        "scenarios": scenarios,
        "ranking": [scenario["label"] for scenario in ranking],
        "ranking_note": ranking_note,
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
