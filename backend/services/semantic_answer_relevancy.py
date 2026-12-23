"""Semantic Answer Relevancy, scored alongside the lexical metric.

The lexical scorer in :mod:`backend.services.evaluation_metrics` counts
question tokens that appear in the answer. It cannot tell that
"Employees may carry unused leave into the next quarter" answers "Can unused
leave be carried over?" without repeating the word *carry*. This module adds a
second, reference-free judgment without changing the lexical formula:

* Split the answer into sentences, bullets, and table rows.
* Score each segment against the question with two semantic judges and keep the
  higher: the CrossEncoder already loaded for retrieval reranking (sigmoid
  logits) and MiniLM cosine similarity. The CrossEncoder is decisive on prose
  paraphrases but scores well-formed table rows near zero; the embedding judge
  is stable on rows and short sentences. A segment counts as relevant if either
  judge finds it relevant. Average the best three segments.
* Apply a deterministic answer-shape gate derived from the existing intent
  classifier (list items, counts, dates, yes/no, summary).
* Composite = 0.7 * sentence relevance + 0.3 * shape gate. A terse answer
  (one segment, at most four content tokens) that matches an objective requested
  shape (a number, a date, a yes/no stance) scores its shape gate directly:
  there is no wording whose semantics could be compared.

Reference-free means relevancy, not correctness: an answer that addresses the
question with the wrong fact can still score high here. Faithfulness and
citation metrics are the correctness checks.

If neither semantic judge can run, the metric is ``not_computed``. No LLM judge
is involved, and repeated calls reuse cached pair scores, so a rerun over a
fixed answer set returns identical numbers.

Honest refusals are ``not_applicable`` here (as they are for faithfulness):
there is no answer content whose relevancy can be judged.
"""

from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass
from typing import Sequence

from backend.models.evaluation import EvaluationMetricResult
from backend.services.evaluation_metrics import content_tokens, split_claims

SEMANTIC_AR_METHODOLOGY_VERSION = "cross-encoder-embedding-semantic-relevancy-v1"
SENTENCE_WEIGHT = 0.7
INTENT_WEIGHT = 0.3
TOP_SENTENCE_COUNT = 3
MAX_SEGMENTS = 60
MAX_SEGMENT_CHARS = 400
TERSE_CONTENT_TOKEN_LIMIT = 4
_PAIR_CACHE_LIMIT = 8192

_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_TABLE_SEPARATOR = re.compile(r"^[\s|:\-]+$")
_HAS_ALNUM = re.compile(r"[a-z0-9]", re.IGNORECASE)

_REFUSAL_PATTERNS = (
    r"could(?:n't| not) find",
    r"\bnot (?:present|found|available) in (?:the )?(?:knowledge base|context|documents|retrieved evidence)\b",
    r"i (?:don't|do not) have (?:that|this|enough) information",
    r"\bno (?:relevant )?information\b",
    r"unable to (?:answer|find)",
    r"\bthe context does not provide\b",
    r"\bnot found in the current knowledge base\b",
    r"\bnot (?:covered|mentioned|specified) in (?:the )?(?:provided|retrieved|available) (?:context|documents|evidence)\b",
)
_REFUSAL_RE = re.compile("|".join(_REFUSAL_PATTERNS), re.IGNORECASE)

_NUMBER_ANSWER_RE = re.compile(
    r"\b(?:\d+(?:[.,]\d+)?\s*(?:%|percent|days?|weeks?|months?|years?|hours?|employees?|people|projects?|allocations?)?|none|zero)\b",
    re.IGNORECASE,
)
_DATE_ANSWER_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"q[1-4]|fy\d{2,4}|20\d{2})\b",
    re.IGNORECASE,
)
_YES_NO_ANSWER_RE = re.compile(r"^\s*(?:yes|no|not|cannot|can't|may not|must|allowed|prohibited)\b", re.IGNORECASE)
_YES_NO_WORD_RE = re.compile(r"\b(?:yes|no|not|never|allowed|permitted|prohibited|required|optional)\b", re.IGNORECASE)
_TIME_WORD_RE = re.compile(
    r"\b(?:before|after|during|upon|immediately|periodically|annually|quarterly|"
    r"monthly|weekly|daily|regularly|ongoing|prior to|following|once|as soon as|"
    r"at least|every\s+\w+)\b",
    re.IGNORECASE,
)

_EXPECTS_NUMBER_RE = re.compile(
    r"\b(?:how many|how much|number of|total number|count of|percentage|percent|"
    r"what (?:is|was) the (?:total|budget|cost|salary|amount|price))\b",
    re.IGNORECASE,
)
_EXPECTS_DATE_RE = re.compile(
    r"^\s*(?:when|at what time)\b|\b(?:what|which)\s+(?:date|day|month|year)\b|"
    r"\b(?:deadline|due date|start date|end date|timeline|scheduled)\b",
    re.IGNORECASE,
)
_EXPLICIT_COUNT_RE = re.compile(
    r"\b(?:top|first|last)\s+(\d{1,2})\b|\b(\d{1,2})\s+(?:items?|examples?|ways?|steps?|types?|benefits?|points?)\b",
    re.IGNORECASE,
)
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_EXPLICIT_COUNT_WORD_RE = re.compile(
    r"\b(?:top|first|last)\s+(one|two|three|four|five|six|seven|eight|nine|ten)\b|"
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:items?|examples?|ways?|steps?|types?|benefits?|points?)\b",
    re.IGNORECASE,
)
_LIST_ITEM_RE = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+\S")
_BOLD_ITEM_RE = re.compile(r"(?m)^\s*\*\*[^*]+\*\*:?\s+\S")

_PAIR_CACHE: dict[tuple[str, str], float] = {}
_PAIR_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True)
class SemanticRelevancyAssessment:
    """Per-answer evidence behind a semantic relevancy score."""

    status: str
    sentence_score: float
    intent_score: float
    composite: float | None
    intent_kind: str
    backend: str
    segments: tuple[tuple[str, float], ...]
    notes: tuple[str, ...]


def _result(score: float | None, status: str, explanation: str) -> EvaluationMetricResult:
    return EvaluationMetricResult(
        metric_name="answer_relevancy_semantic",
        name="answer_relevancy_semantic",
        score=score,
        value=score,
        status=status,
        explanation=explanation,
        reason=explanation,
    )


def _segments(answer: str) -> list[str]:
    """Split an answer into sentences, bullets, and table rows."""
    segments: list[str] = []
    for line in (answer or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if _TABLE_SEPARATOR.match(line) and "-" in line:
            continue
        if line.startswith("|") or line.count("|") >= 2:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            row = " — ".join(cell for cell in cells if cell)
            if _HAS_ALNUM.search(row):
                segments.append(row)
            continue
        line = _BULLET_PREFIX.sub("", line).strip()
        for part in split_claims(line):
            part = part.strip(" \t*•")
            if _HAS_ALNUM.search(part):
                segments.append(part)
    if len(segments) > MAX_SEGMENTS:
        stride = len(segments) / MAX_SEGMENTS
        segments = [segments[int(index * stride)] for index in range(MAX_SEGMENTS)]
    return [segment[:MAX_SEGMENT_CHARS] for segment in segments]


def _is_refusal_answer(answer: str, segments: Sequence[str]) -> bool:
    if not segments:
        return False
    hits = sum(1 for segment in segments if _REFUSAL_RE.search(segment))
    # A single "not found" clause inside an otherwise substantive answer is a
    # scope caveat, not a refusal; require the refusal to cover most segments.
    return hits > 0 and hits * 2 > len(segments)


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def _cross_encoder_scores(pairs: Sequence[tuple[str, str]]) -> list[float] | None:
    from backend.services.hybrid_search import HybridSearchService

    model = HybridSearchService._reranker()
    raw_scores = model.predict(list(pairs))
    return [_sigmoid(float(score)) for score in raw_scores]


def _embedding_scores(pairs: Sequence[tuple[str, str]]) -> list[float] | None:
    from backend.services.embedding_service import generate_embeddings

    texts: list[str] = []
    for question, segment in pairs:
        texts.extend((question, segment))
    vectors = generate_embeddings(texts)
    if len(vectors) != len(texts):
        return None
    scores: list[float] = []
    for index in range(0, len(vectors), 2):
        left, right = vectors[index], vectors[index + 1]
        dot = sum(a * b for a, b in zip(left, right))
        left_norm = math.sqrt(sum(a * a for a in left))
        right_norm = math.sqrt(sum(b * b for b in right))
        if not left_norm or not right_norm:
            scores.append(0.0)
            continue
        scores.append(max(0.0, min(1.0, dot / (left_norm * right_norm))))
    return scores


def _combined_scores(pairs: Sequence[tuple[str, str]]) -> tuple[list[float] | None, str]:
    """Both judges, keeping the higher score per pair."""
    cross_encoder: list[float] | None = None
    embeddings: list[float] | None = None
    try:
        cross_encoder = _cross_encoder_scores(pairs)
    except Exception:
        cross_encoder = None
    try:
        embeddings = _embedding_scores(pairs)
    except Exception:
        embeddings = None
    if cross_encoder is not None and len(cross_encoder) != len(pairs):
        cross_encoder = None
    if embeddings is not None and len(embeddings) != len(pairs):
        embeddings = None
    if cross_encoder is None and embeddings is None:
        return None, "unavailable"
    if cross_encoder is None:
        return embeddings, "minilm-cosine"
    if embeddings is None:
        return cross_encoder, "cross-encoder"
    return [max(ce, emb) for ce, emb in zip(cross_encoder, embeddings)], "cross-encoder+minilm"


def _score_pairs(question: str, segments: Sequence[str]) -> tuple[list[float], str] | None:
    """Score (question, segment) pairs, cache hits first, one batched call for misses."""
    keys = [(question, segment) for segment in segments]
    missing: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    with _PAIR_CACHE_LOCK:
        cached_hits = any(key in _PAIR_CACHE for key in keys)
        for key in keys:
            if key not in _PAIR_CACHE and key not in seen:
                seen.add(key)
                missing.append(key)

    backend = "cache" if not missing else ""
    if missing:
        computed, backend = _combined_scores(missing)
        if computed is None:
            return None
        with _PAIR_CACHE_LOCK:
            if len(_PAIR_CACHE) > _PAIR_CACHE_LIMIT:
                _PAIR_CACHE.clear()
            for key, score in zip(missing, computed):
                _PAIR_CACHE[key] = score
        if cached_hits:
            backend = f"cache+{backend}"

    with _PAIR_CACHE_LOCK:
        scores = [_PAIR_CACHE.get(key) for key in keys]
    if any(score is None for score in scores):
        return None
    return [float(score) for score in scores], backend


def _explicit_expected_count(question: str) -> int:
    match = _EXPLICIT_COUNT_RE.search(question or "")
    if match:
        return max(1, int(match.group(1) or match.group(2)))
    word_match = _EXPLICIT_COUNT_WORD_RE.search(question or "")
    if word_match:
        word = (word_match.group(1) or word_match.group(2) or "").lower()
        return _NUMBER_WORDS.get(word, 2)
    return 2


def _count_table_rows(answer: str) -> int:
    """Data rows across Markdown tables, excluding each table's header row."""
    rows = 0
    in_table = False
    for line in (answer or "").splitlines():
        stripped = line.strip()
        if _TABLE_SEPARATOR.match(stripped) and "-" in stripped:
            continue
        if stripped.startswith("|") and _HAS_ALNUM.search(stripped):
            if in_table:
                rows += 1
            in_table = True
        else:
            in_table = False
    return rows


def _count_list_items(answer: str) -> int:
    return (
        len(_LIST_ITEM_RE.findall(answer or ""))
        + len(_BOLD_ITEM_RE.findall(answer or ""))
        + _count_table_rows(answer)
    )


def _intent_gate(question: str, answer: str) -> tuple[float, str, list[str], bool]:
    """Answer-shape gate in [0, 1], its notes, and whether it is objective.

    ``objective`` is true when the gate checks a requested datum (a quantity, a
    date, a yes/no stance) rather than prose coverage.
    """
    from backend.services.query_intent import classify_query_intent

    intent = classify_query_intent(question)
    kind = intent.kind
    notes: list[str] = []
    gate = 1.0
    objective = False

    if kind in {"list", "multi_part", "category"}:
        expected = _explicit_expected_count(question)
        items = _count_list_items(answer)
        if items:
            gate = min(1.0, items / expected)
            notes.append(f"{items}/{expected} list items")
        elif "," in answer or " and " in answer:
            gate = 0.5
            notes.append("list requested but items are not itemised")
        else:
            gate = 0.0
            notes.append("list requested but no items found")
    elif kind == "count":
        objective = True
        gate = 1.0 if _NUMBER_ANSWER_RE.search(answer) else 0.2
        notes.append("numeric answer present" if gate == 1.0 else "count requested but no number in answer")
    elif kind == "date_timeline":
        objective = True
        has_time = bool(_DATE_ANSWER_RE.search(answer) or _TIME_WORD_RE.search(answer))
        gate = 1.0 if has_time else 0.2
        notes.append("date/timeline answer present" if has_time else "date requested but none in answer")
    elif kind == "yes_no":
        objective = True
        if _YES_NO_ANSWER_RE.search(answer):
            gate = 1.0
            notes.append("explicit yes/no opening")
        elif _YES_NO_WORD_RE.search(answer):
            gate = 0.8
            notes.append("yes/no wording present but not opening")
        else:
            gate = 0.5
            notes.append("yes/no question answered without a definite stance")
    elif kind == "summary":
        segment_count = len(_segments(answer))
        gate = 1.0 if segment_count >= 2 else 0.5
        notes.append(f"summary has {segment_count} segment(s)")

    if _EXPECTS_NUMBER_RE.search(question or ""):
        objective = True
        number_gate = 1.0 if _NUMBER_ANSWER_RE.search(answer) else 0.2
        if number_gate < gate:
            gate = number_gate
            notes.append("question asks for a quantity but the answer states none")
    if _EXPECTS_DATE_RE.search(question or ""):
        objective = True
        has_time = bool(_DATE_ANSWER_RE.search(answer) or _TIME_WORD_RE.search(answer))
        date_gate = 1.0 if has_time else 0.2
        if date_gate < gate:
            gate = date_gate
            notes.append("question asks for a date/timeline but the answer states none")

    return max(0.0, min(1.0, gate)), kind, notes, objective


def assess_answer_relevancy(question: str, answer: str) -> SemanticRelevancyAssessment:
    """Compute the semantic relevancy assessment used by the metric wrapper."""
    segments = _segments(answer or "")
    if not (answer or "").strip():
        return SemanticRelevancyAssessment(
            status="not_applicable", sentence_score=0.0, intent_score=0.0, composite=None,
            intent_kind="", backend="", segments=(), notes=("no answer",),
        )
    if _is_refusal_answer(answer, segments):
        return SemanticRelevancyAssessment(
            status="not_applicable", sentence_score=0.0, intent_score=0.0, composite=None,
            intent_kind="", backend="", segments=(), notes=("refusal",),
        )
    if not content_tokens(question):
        return SemanticRelevancyAssessment(
            status="not_computed", sentence_score=0.0, intent_score=0.0, composite=None,
            intent_kind="", backend="", segments=(), notes=("question has no content tokens",),
        )
    gate, kind, gate_notes, objective = _intent_gate(question, answer)
    if not segments:
        return SemanticRelevancyAssessment(
            status="not_computed", sentence_score=0.0, intent_score=gate, composite=None,
            intent_kind=kind, backend="", segments=(), notes=("answer has no scorable segments",),
        )
    scored = _score_pairs(question, segments)
    if scored is None:
        return SemanticRelevancyAssessment(
            status="not_computed", sentence_score=0.0, intent_score=gate, composite=None,
            intent_kind=kind, backend="unavailable", segments=(),
            notes=("semantic scorer unavailable",) + tuple(gate_notes),
        )
    scores, backend = scored
    ranked = sorted(zip(segments, scores), key=lambda item: item[1], reverse=True)
    top = ranked[: min(TOP_SENTENCE_COUNT, len(ranked))]
    sentence_score = sum(score for _, score in top) / len(top)
    composite = SENTENCE_WEIGHT * sentence_score + INTENT_WEIGHT * gate
    if (
        objective
        and gate >= 0.8
        and len(segments) == 1
        and len(content_tokens(segments[0])) <= TERSE_CONTENT_TOKEN_LIMIT
    ):
        # A bare number/date/yes-no has no wording to compare semantically;
        # whether it matches the requested shape is the only signal available.
        sentence_score = gate
        composite = gate
        gate_notes.append("terse answer scored by requested shape")
    return SemanticRelevancyAssessment(
        status="computed",
        sentence_score=sentence_score,
        intent_score=gate,
        composite=max(0.0, min(1.0, composite)),
        intent_kind=kind,
        backend=backend,
        segments=tuple((text, score) for text, score in ranked),
        notes=tuple(gate_notes),
    )


def score_answer_relevancy_semantic(question: str, answer: str) -> EvaluationMetricResult:
    """Semantic answer relevancy that runs alongside ``answer_relevancy``."""
    assessment = assess_answer_relevancy(question, answer)
    if assessment.status == "not_applicable":
        reason = (
            "No generated answer was available to evaluate for semantic relevancy."
            if assessment.notes == ("no answer",)
            else "The response is a no-answer refusal with no content whose relevancy can be judged."
        )
        return _result(None, "not_applicable", reason)
    if assessment.status == "not_computed":
        return _result(
            None,
            "not_computed",
            "Semantic relevancy could not be computed: " + "; ".join(assessment.notes) + ".",
        )
    top_text = assessment.segments[0][0] if assessment.segments else ""
    preview = top_text[:120] + ("…" if len(top_text) > 120 else "")
    return _result(
        assessment.composite,
        "computed",
        f"mean of top {min(TOP_SENTENCE_COUNT, len(assessment.segments))} segment relevancy "
        f"{assessment.sentence_score:.3f} (higher of CrossEncoder and MiniLM cosine per segment; "
        f"backend={assessment.backend}) and answer-shape gate "
        f"{assessment.intent_score:.3f} (intent={assessment.intent_kind}"
        f"{'; ' + '; '.join(assessment.notes) if assessment.notes else ''}); "
        f"composite = {SENTENCE_WEIGHT:.1f}×segment + {INTENT_WEIGHT:.1f}×shape. "
        f"Closest segment: \"{preview}\".",
    )
