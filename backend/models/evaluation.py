"""Schemas for RAG evaluation records and metric results.

Metric calculators live in ``backend.services.evaluation_metrics``. Missing
ground truth yields not_applicable (never zero) for reference-dependent metrics.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

EvaluationType = Literal["benchmark", "live"]
MetricStatus = Literal["computed", "not_computed", "not_applicable"]

SUPPORTED_METRICS = (
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
    "citation_correctness",
    "response_latency",
)

# Metrics that require a reference/ground-truth answer.
REFERENCE_DEPENDENT_METRICS = frozenset({"context_recall"})

# Metrics that can be scored from the question, answer, and contexts alone.
REFERENCE_FREE_METRICS = frozenset(
    {
        "faithfulness",
        "answer_relevancy",
        "context_precision",
        "citation_correctness",
        "response_latency",
    }
)

MISSING_GROUND_TRUTH_SENTINELS = frozenset(
    {
        "",
        "n/a",
        "na",
        "none",
        "null",
        "to_be_verified",
        "tbd",
        "unknown",
    }
)


def has_usable_ground_truth_value(value: str | None) -> bool:
    if value is None:
        return False
    normalized = value.strip().lower()
    return bool(normalized) and normalized not in MISSING_GROUND_TRUTH_SENTINELS


class EvaluationMetricResult(BaseModel):
    """One named metric on an evaluation record."""

    metric_name: str = ""
    name: str = ""
    score: float | None = None
    value: float | None = None
    status: MetricStatus
    explanation: str | None = None
    reason: str | None = None

    @model_validator(mode="before")
    @classmethod
    def unify_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        status = data.get("status")
        if status in {"n_a", "na", "N/A", "n/a"}:
            data = {**data, "status": "not_applicable"}
        metric_name = data.get("metric_name") or data.get("name") or ""
        score = data["score"] if "score" in data else data.get("value")
        explanation = data["explanation"] if data.get("explanation") is not None else data.get("reason")
        return {
            **data,
            "metric_name": metric_name,
            "name": data.get("name") or metric_name,
            "score": score,
            "value": data.get("value") if data.get("value") is not None else score,
            "explanation": explanation,
            "reason": data.get("reason") if data.get("reason") is not None else explanation,
        }


class BenchmarkQuestion(BaseModel):
    """A fixed item extracted from the canonical evaluation question PDF."""

    id: str
    category: str
    question: str
    ground_truth: str | None = None
    expected_sources: list[Any] = Field(default_factory=list)
    difficulty: str = "medium"
    ground_truth_status: str | None = None
    source_reference: str | None = None


class BenchmarkEvaluationRecord(BaseModel):
    evaluation_type: Literal["benchmark"] = "benchmark"
    record_id: str
    question_id: str
    category: str
    question: str
    answer: str
    contexts: list[str] = Field(default_factory=list)
    retrieved_contexts: list[Any] = Field(default_factory=list)
    source_metadata: list[Any] = Field(default_factory=list)
    citations: list[Any] = Field(default_factory=list)
    latency_ms: float
    metrics: list[EvaluationMetricResult] = Field(default_factory=list)
    timestamp: str
    difficulty: str | None = None
    expected_sources: list[Any] = Field(default_factory=list)
    ground_truth: str | None = None
    source_reference: str | None = None
    cache_status: Literal["hit", "miss", "bypassed", "unknown"] = "unknown"
    benchmark_run_id: str | None = None
    status: Literal["completed", "failed"] = "completed"
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    timings: dict[str, float] = Field(default_factory=dict)
    dataset_sha256: str | None = None
    reference_dataset_sha256: str | None = None
    ground_truth_pdf_sha256: str | None = None
    evaluation_methodology_version: str | None = None
    model_configuration: dict[str, Any] | None = None


class LiveEvaluationArtifacts(BaseModel):
    """Artifacts captured from one production RAG execution for live scoring."""

    query: str
    answer: str
    retrieved_contexts: list[Any] = Field(default_factory=list)
    retrieval_context_text: str | None = None
    source_metadata: list[Any] = Field(default_factory=list)
    citations: list[Any] = Field(default_factory=list)
    retrieval_latency_ms: float | None = None
    generation_latency_ms: float | None = None
    response_latency_ms: float | None = None
    cache_status: Literal["hit", "miss", "bypassed", "unknown"] = "unknown"
    cache_similarity: float | None = None
    timings: dict[str, float] = Field(default_factory=dict)
    request_id: str | None = None
    conversation_id: str | None = None
    ground_truth: str | None = None
    expected_sources: list[Any] | None = None
    # ``provider:model`` that produced the answer, including when a fallback
    # provider served it.
    answer_provider: str | None = None


class LiveEvaluationRecord(BaseModel):
    evaluation_type: Literal["live"] = "live"
    record_id: str
    evaluation_id: str | None = None
    query: str
    answer: str
    generated_answer: str | None = None
    contexts: list[str] = Field(default_factory=list)
    retrieved_contexts: list[Any] = Field(default_factory=list)
    retrieval_context_text: str | None = None
    source_metadata: list[Any] = Field(default_factory=list)
    citations: list[Any] = Field(default_factory=list)
    latency_ms: float | None = None
    retrieval_latency_ms: float | None = None
    generation_latency_ms: float | None = None
    response_latency_ms: float | None = None
    cache_status: Literal["hit", "miss", "bypassed", "unknown"] = "unknown"
    cache_similarity: float | None = None
    metrics: list[EvaluationMetricResult] = Field(default_factory=list)
    metric_results: list[EvaluationMetricResult] = Field(default_factory=list)
    timestamp: str
    ground_truth: str | None = None
    expected_sources: list[Any] | None = None
    request_id: str | None = None
    conversation_id: str | None = None
    answer_provider: str | None = None
    status: Literal["evaluating", "completed", "failed"] = "completed"
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    timings: dict[str, float] = Field(default_factory=dict)
