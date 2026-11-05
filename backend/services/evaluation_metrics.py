"""Deterministic RAG evaluation metrics (no placeholder scores).

Ragas is not a project dependency. These scorers are local, reproducible, and
use only the artifacts already produced by RAG (question, answer, retrieved
contexts, citations, measured latency) plus ground truth *after* answering.

Methodology
-----------
Tokenization is whitespace/alphanumeric, lowercased, with a small English
stopword list removed. Scores are in ``[0, 1]`` except response latency,
which is the measured duration in milliseconds.

Faithfulness
    Split the answer into claim sentences. A claim is supported when its
    content-token coverage in the concatenated retrieved context is at least
    ``CLAIM_SUPPORT_THRESHOLD``. Score = supported claims / total claims.
    Refusal answers with no factual claims are ``not_applicable``. Missing
    answers or retrieved context are ``not_applicable``.

Answer Relevancy
    Fraction of query-scope content tokens that appear in the answer
    (term coverage), with request verbs, format words, and explicit length
    instructions excluded from topical scope. This is lexical, not an LLM judge.

Context Precision
    For each retrieved context chunk, the chunk is relevant if question-token
    coverage in that chunk meets ``CHUNK_RELEVANCE_THRESHOLD`` (or at least
    two overlapping content tokens, or one when the question is very short).
    Score = relevant chunks / retrieved chunks. Does not require ground truth;
    an empty retrieved set is ``not_applicable`` because there is no denominator.

Context Recall
    Fraction of ground-truth content tokens present in retrieved context.
    Requires a usable ground-truth answer. Missing / empty / TO_BE_VERIFIED
    ground truth yields ``score=None`` and ``status=not_applicable``.

Citation Correctness
    Each cited source must match a retrieved source filename or appear in
    retrieved evidence text. No citations => ``not_applicable`` (not scored as
    0). Never invents a score when citations cannot be inspected.

Response Latency
    Pass-through of the caller-measured RAG latency. Never estimated.
"""

from __future__ import annotations

import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Mapping, Sequence

from backend.models.evaluation import (
    REFERENCE_DEPENDENT_METRICS,
    SUPPORTED_METRICS,
    EvaluationMetricResult,
    has_usable_ground_truth_value,
)
from backend.config import settings

CLAIM_SUPPORT_THRESHOLD = 0.5
CHUNK_RELEVANCE_THRESHOLD = 0.25
SHORT_QUESTION_TOKEN_LIMIT = 3
EVALUATION_METHODOLOGY_VERSION = "deterministic-token-coverage-v1"

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "if", "in", "on", "at", "to",
        "for", "of", "by", "with", "from", "as", "is", "are", "was", "were",
        "be", "been", "being", "this", "that", "these", "those", "it", "its",
        "he", "she", "they", "them", "his", "her", "their", "who", "what",
        "which", "when", "where", "why", "how", "do", "does", "did", "can",
        "could", "should", "would", "will", "not", "no", "yes", "please",
    }
)

_REFUSAL_PATTERNS = (
    r"could(?:n't| not) find",
    r"not (?:present|found|available) in (?:the )?(?:knowledge base|context|documents)",
    r"i don't have (?:that|this|enough) information",
    r"no (?:relevant )?information",
    r"unable to (?:answer|find)",
)

_SOURCE_NAME_RE = re.compile(
    r"\b[\w.\- ]+\.(?:pdf|xlsx|xls|csv|docx|doc|pptx|ppt|md|txt|png|jpg|jpeg)\b",
    re.IGNORECASE,
)
_METRIC_EXECUTOR = ThreadPoolExecutor(
    max_workers=max(1, settings.eval_metric_concurrency),
    thread_name_prefix="evaluation-metric",
)


def tokenize(text: str | None) -> list[str]:
    if not text:
        return []
    return [tok for tok in re.findall(r"[a-z0-9]+", text.lower()) if tok]


def content_tokens(text: str | None) -> set[str]:
    return {tok for tok in tokenize(text) if tok not in _STOPWORDS and len(tok) > 1}


def _coverage(needle: set[str], haystack: set[str]) -> float:
    if not needle:
        return 0.0
    return len(needle & haystack) / len(needle)


def split_claims(answer: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", answer.strip())
    return [part.strip() for part in parts if part.strip()]


def is_refusal_answer(answer: str) -> bool:
    lowered = (answer or "").strip().lower()
    if not lowered:
        return False
    return any(re.search(pattern, lowered) for pattern in _REFUSAL_PATTERNS)


def _metric(
    name: str,
    score: float | None,
    status: str,
    explanation: str,
) -> EvaluationMetricResult:
    return EvaluationMetricResult(
        metric_name=name,
        name=name,
        score=score,
        value=score,
        status=status,
        explanation=explanation,
        reason=explanation,
    )


def _concat_contexts(contexts: Sequence[str]) -> str:
    return "\n".join(ctx for ctx in contexts if ctx)


def score_faithfulness(answer: str, contexts: Sequence[str]) -> EvaluationMetricResult:
    name = "faithfulness"
    if not (answer or "").strip():
        return _metric(name, None, "not_applicable", "No generated answer was available to evaluate for faithfulness.")
    if not any((context or "").strip() for context in contexts):
        return _metric(name, None, "not_applicable", "Faithfulness requires retrieved context; no evidence was available.")
    if is_refusal_answer(answer):
        return _metric(
            name,
            None,
            "not_applicable",
            "The response is a no-answer refusal with no factual claims to compare against retrieved evidence.",
        )
    claims = split_claims(answer)
    context_tokens = content_tokens(_concat_contexts(contexts))
    if not claims:
        return _metric(name, None, "not_computed", "Answer contained no evaluable claims.")
    supported = 0
    details: list[str] = []
    for claim in claims:
        tokens = content_tokens(claim)
        if not tokens:
            details.append("empty-claim")
            continue
        coverage = _coverage(tokens, context_tokens)
        ok = coverage >= CLAIM_SUPPORT_THRESHOLD
        if ok:
            supported += 1
        details.append(f"{coverage:.2f}{'+' if ok else '-'}")
    evaluable_claims = sum(1 for claim in claims if content_tokens(claim))
    if not evaluable_claims:
        return _metric(
            name,
            None,
            "not_applicable",
            "Answer contained no content-bearing claims that could be checked against retrieved context.",
        )
    score = supported / evaluable_claims
    return _metric(
        name,
        score,
        "computed",
        f"{supported}/{evaluable_claims} content-bearing answer claims supported by retrieved context "
        f"(token coverage >= {CLAIM_SUPPORT_THRESHOLD}; per-claim {', '.join(details)}).",
    )


def score_answer_relevancy(question: str, answer: str) -> EvaluationMetricResult:
    name = "answer_relevancy"
    if not (answer or "").strip():
        return _metric(name, None, "not_applicable", "No generated answer was available to evaluate for relevancy.")
    from backend.services.query_intent import classify_query_intent, parse_response_length

    intent = classify_query_intent(question)
    q_tokens = content_tokens(question)
    # These tokens express the requested operation/shape, not the topic an
    # answer needs to repeat. Keep named entities and subject terms in scope.
    q_tokens.difference_update({
        "summarize", "summary", "overview", "list", "enumerate", "explain",
        "describe", "compare", "comparison", "brief", "concise", "word",
        "words", "sentence", "sentences", "paragraph", "paragraphs",
    })
    length = parse_response_length(question)
    if length.explicit:
        q_tokens.discard(str(length.words))
    if not q_tokens:
        return _metric(name, None, "not_computed", "Question has no content tokens to measure relevancy against.")
    answer_tokens = content_tokens(answer)
    topical_coverage = _coverage(q_tokens, answer_tokens)
    coverage = topical_coverage
    format_note = ""
    if intent.kind == "list":
        list_items = len(re.findall(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+\S", answer))
        list_items += len(re.findall(r"(?m)^\s*\*\*[^*]+\*\*:?\s+\S", answer))
        if list_items < 2:
            coverage *= list_items / 2
            format_note = f"; {list_items}/2 minimum items for a plural/list request"
    if intent.kind == "summary" and length.words:
        answer_word_count = len(re.findall(r"\b[\w'-]+\b", answer))
        tolerance = max(10, int(length.words * settings.word_count_tolerance))
        if abs(answer_word_count - length.words) > tolerance:
            coverage *= 0.8
            format_note = f"; summary length {answer_word_count} words is outside the requested target range"
    return _metric(
        name,
        coverage,
        "computed",
        f"{int(topical_coverage * len(q_tokens))}/{len(q_tokens)} query-scope tokens appear in the generated answer (intent={intent.kind}{format_note}); final score also applies requested-format/length checks. Lexical coverage is not a semantic judge.",
    )


def score_context_precision(question: str, contexts: Sequence[str]) -> EvaluationMetricResult:
    name = "context_precision"
    chunks = [ctx for ctx in contexts if (ctx or "").strip()]
    if not chunks:
        return _metric(
            name,
            None,
            "not_applicable",
            "No retrieved context chunks were available to calculate precision.",
        )
    q_tokens = content_tokens(question)
    if not q_tokens:
        return _metric(name, None, "not_computed", "Question has no content tokens to judge context relevance.")
    relevant = 0
    for chunk in chunks:
        overlap = content_tokens(chunk) & q_tokens
        coverage = _coverage(q_tokens, content_tokens(chunk))
        min_overlap = 1 if len(q_tokens) <= SHORT_QUESTION_TOKEN_LIMIT else 2
        if coverage >= CHUNK_RELEVANCE_THRESHOLD or len(overlap) >= min_overlap:
            relevant += 1
    score = relevant / len(chunks)
    return _metric(
        name,
        score,
        "computed",
        f"{relevant}/{len(chunks)} retrieved chunks contain question-relevant tokens "
        f"(coverage >= {CHUNK_RELEVANCE_THRESHOLD} or >= {min_overlap} overlapping content tokens).",
    )


def score_context_recall(ground_truth: str | None, contexts: Sequence[str]) -> EvaluationMetricResult:
    name = "context_recall"
    if not has_usable_ground_truth_value(ground_truth):
        return _metric(
            name,
            None,
            "not_applicable",
            "Context recall requires a usable ground-truth answer; missing/empty/TO_BE_VERIFIED is N/A, not zero.",
        )
    if not any((context or "").strip() for context in contexts):
        return _metric(
            name,
            None,
            "not_applicable",
            "Context recall requires retrieved context; no evidence was retrieved, so a coverage ratio has no meaningful denominator.",
        )
    gt_tokens = content_tokens(ground_truth)
    if not gt_tokens:
        return _metric(
            name,
            None,
            "not_applicable",
            "Ground truth has no content tokens after normalization.",
        )
    coverage = _coverage(gt_tokens, content_tokens(_concat_contexts(contexts)))
    return _metric(
        name,
        coverage,
        "computed",
        f"{int(coverage * len(gt_tokens))}/{len(gt_tokens)} ground-truth content tokens appear in retrieved context.",
    )


def _normalize_source_name(value: str) -> str:
    return Path(str(value).strip()).name.casefold()


def citation_source_names(citations: Sequence[Any]) -> list[str]:
    names: list[str] = []
    for item in citations or []:
        if item is None:
            continue
        if isinstance(item, str):
            text = item.strip()
            if text:
                names.append(text)
                names.extend(_SOURCE_NAME_RE.findall(text))
            continue
        if isinstance(item, Mapping):
            for key in ("documentName", "filename", "source_file", "source", "name", "file"):
                val = item.get(key)
                if val:
                    names.append(str(val))
            continue
        names.append(str(item))
    # Preserve order, drop empties
    seen: set[str] = set()
    unique: list[str] = []
    for name in names:
        cleaned = Path(name.strip()).name
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            unique.append(cleaned)
    return unique


def _source_contexts(contexts: Sequence[str]) -> dict[str, list[str]]:
    """Group retrieved evidence text by an explicit source label."""
    grouped: dict[str, list[str]] = {}
    source_header = re.compile(r"(?im)^\s*SOURCE\s*:\s*(.+?)\s*$")
    filename_prefix = re.compile(
        r"^\s*(.+?\.(?:pdf|xlsx|xls|csv|docx|doc|pptx|ppt|md|txt|png|jpg|jpeg))\s*:\s*",
        re.I,
    )
    for context in contexts or []:
        if not isinstance(context, str) or not context.strip():
            continue
        headers = list(source_header.finditer(context))
        if headers:
            for index, match in enumerate(headers):
                key = _normalize_source_name(match.group(1))
                end = headers[index + 1].start() if index + 1 < len(headers) else len(context)
                grouped.setdefault(key, []).append(context[match.end():end])
            continue
        prefix = filename_prefix.match(context)
        if prefix:
            grouped.setdefault(_normalize_source_name(prefix.group(1)), []).append(context[prefix.end():])
    return grouped


def evidence_source_names(contexts: Sequence[str], citations: Sequence[Any]) -> set[str]:
    names = {_normalize_source_name(n) for n in citation_source_names(citations)}
    for ctx in contexts or []:
        if not isinstance(ctx, str):
            continue
        for match in _SOURCE_NAME_RE.findall(ctx):
            names.add(_normalize_source_name(match))
        for line in ctx.splitlines():
            if line.lower().startswith("source"):
                names.add(_normalize_source_name(line.split(":", 1)[-1]))
    return {n for n in names if n}


def score_citation_correctness(
    citations: Sequence[Any],
    contexts: Sequence[str],
    expected_sources: Sequence[Any] | None = None,
    answer: str | None = None,
) -> EvaluationMetricResult:
    name = "citation_correctness"
    if not any((context or "").strip() for context in contexts):
        return _metric(
            name,
            None,
            "not_applicable",
            "Citation correctness requires retrieved context to verify a citation; no context was available.",
        )
    if not (answer or "").strip():
        return _metric(
            name,
            None,
            "not_applicable",
            "Citation correctness requires a generated answer to verify source support.",
        )
    cited = citation_source_names(citations)
    if not cited:
        # Also look for filenames mentioned in the answer-like citation strings only.
        return _metric(
            name,
            None,
            "not_applicable",
            "No citations were produced; citation correctness is N/A rather than a fabricated 0.",
        )
    # Source presence alone is not enough: each cited document must support at
    # least one content-bearing claim in the generated answer.
    by_source = _source_contexts(contexts)
    claims = [
        claim for claim in split_claims(answer)
        if not re.match(r"^\s*#{1,6}\s+", claim)
        and len(content_tokens(re.sub(r"^\s*#+\s*", "", claim))) >= 2
    ]

    supported = 0
    notes: list[str] = []
    for cited_name in cited:
        key = _normalize_source_name(cited_name)
        source_tokens = content_tokens(_concat_contexts(by_source.get(key, [])))
        supporting_claims = [
            claim for claim in claims
            if _coverage(content_tokens(claim), source_tokens) >= CLAIM_SUPPORT_THRESHOLD
        ]
        ok = bool(supporting_claims)
        if ok:
            supported += 1
            notes.append(f"{cited_name}:supports {len(supporting_claims)} answer claim(s)")
        else:
            notes.append(f"{cited_name}:no retrieved support for answer claims")
    score = supported / len(cited)
    return _metric(
        name,
        score,
        "computed",
        f"{supported}/{len(cited)} citations supported by retrieved/source evidence ({'; '.join(notes)}).",
    )


def score_response_latency(latency_ms: float | None) -> EvaluationMetricResult:
    if latency_ms is None:
        return _metric(
            "response_latency",
            None,
            "not_applicable",
            "Response latency was not measured by the production request.",
        )
    return _metric(
        "response_latency",
        float(latency_ms),
        "computed",
        "Measured RAG response latency in milliseconds.",
    )


def compute_evaluation_metrics(
    *,
    question: str,
    answer: str,
    contexts: Sequence[str],
    citations: Sequence[Any],
    latency_ms: float | None,
    ground_truth: str | None = None,
    expected_sources: Sequence[Any] | None = None,
) -> list[EvaluationMetricResult]:
    """Score every supported metric. Never substitutes N/A with zero."""
    jobs = (
        ("faithfulness", lambda: score_faithfulness(answer, contexts)),
        ("answer_relevancy", lambda: score_answer_relevancy(question, answer)),
        ("context_precision", lambda: score_context_precision(question, contexts)),
        ("context_recall", lambda: score_context_recall(ground_truth, contexts)),
        (
            "citation_correctness",
            lambda: score_citation_correctness(
                citations, contexts, expected_sources=expected_sources, answer=answer
            ),
        ),
        ("response_latency", lambda: score_response_latency(latency_ms)),
    )
    futures = [(name, _METRIC_EXECUTOR.submit(fn)) for name, fn in jobs]
    return [future.result() for _, future in futures]


class MetricAggregate(dict):
    """Plain dict aggregate so records serialize without extra dependencies."""


def aggregate_metric_results(records: Sequence[Mapping[str, Any] | Any]) -> dict[str, Any]:
    """Average only ``computed`` scores. N/A is never treated as zero."""
    buckets: dict[str, dict[str, Any]] = {
        name: {
            "metric_name": name,
            "computed_count": 0,
            "not_applicable_count": 0,
            "not_computed_count": 0,
            "scores": [],
        }
        for name in SUPPORTED_METRICS
    }
    latencies: list[float] = []

    for record in records:
        metrics = record.metrics if hasattr(record, "metrics") else record.get("metrics", [])
        latency = record.latency_ms if hasattr(record, "latency_ms") else record.get("latency_ms")
        if latency is not None:
            latencies.append(float(latency))
        for metric in metrics:
            if hasattr(metric, "metric_name"):
                name = metric.metric_name or metric.name
                status = metric.status
                score = metric.score if metric.score is not None else metric.value
            else:
                name = metric.get("metric_name") or metric.get("name")
                status = metric.get("status")
                score = metric.get("score")
                if score is None:
                    score = metric.get("value")
            if name not in buckets:
                continue
            if status in {"n_a", "na", "N/A"}:
                status = "not_applicable"
            if status == "computed":
                buckets[name]["computed_count"] += 1
                if score is not None:
                    buckets[name]["scores"].append(float(score))
            elif status == "not_applicable":
                buckets[name]["not_applicable_count"] += 1
            else:
                buckets[name]["not_computed_count"] += 1

    metrics_out = []
    for name in SUPPORTED_METRICS:
        bucket = buckets[name]
        scores = bucket["scores"]
        average = sum(scores) / len(scores) if scores else None
        metrics_out.append(
            {
                "metric_name": name,
                "computed_count": bucket["computed_count"],
                "not_applicable_count": bucket["not_applicable_count"],
                "not_computed_count": bucket["not_computed_count"],
                "average_score": average,
            }
        )

    latency_scores = buckets["response_latency"]["scores"]
    avg_latency = sum(latency_scores) / len(latency_scores) if latency_scores else (
        sum(latencies) / len(latencies) if latencies else None
    )

    return {
        "total_questions": len(records),
        "metrics": metrics_out,
        "average_response_latency": avg_latency,
    }
