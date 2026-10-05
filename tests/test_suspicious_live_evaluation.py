"""Regression checks for the persisted live result with four perfect metrics."""

from __future__ import annotations

import json
from pathlib import Path

from backend.services.evaluation_metrics import compute_evaluation_metrics


ROOT = Path(__file__).resolve().parents[1]
SUSPICIOUS_RECORD = (
    ROOT
    / "Evaluation"
    / "evaluation_results"
    / "live"
    / "live_c91b8d7cd4614814a9995b80e2d85dc4.json"
)
FRESH_SINGLE_ITEM_RECORD = (
    ROOT
    / "Evaluation"
    / "evaluation_results"
    / "live"
    / "live_b77bd3137dc8419ebc30b48a961fce48.json"
)


def _metric_map(results):
    return {metric.metric_name: metric for metric in results}


def _stored_contexts(record):
    if record.get("contexts"):
        return list(record["contexts"])
    contexts = []
    for item in record["retrieved_contexts"]:
        text = item.get("chunk_text") or item.get("preview") or ""
        source = item.get("filename") or item.get("source_file") or ""
        contexts.append(f"{source}: {text}" if source else text)
    return contexts


def test_exact_suspicious_live_question_recomputes_from_saved_artifacts():
    record = json.loads(SUSPICIOUS_RECORD.read_text(encoding="utf-8"))
    dataset = json.loads((ROOT / "Evaluation" / "evaluation_dataset.json").read_text(encoding="utf-8"))

    assert record["evaluation_type"] == "live"
    assert record["query"] == "What are the security guidelines?"
    assert record.get("ground_truth") is None
    assert record.get("expected_sources") is None
    assert record.get("cache_status", "unknown") == "unknown"
    retrieved_sources = {
        item.get("filename") or item.get("source_file")
        for item in record["retrieved_contexts"]
    }
    assert retrieved_sources == {"hr handbook.pdf", "security policy.pdf"}
    assert set(record["citations"]) == retrieved_sources
    matching_questions = [q for q in dataset["questions"] if q["question"] == record["query"]]
    assert matching_questions == []  # It has a live record ID, not a benchmark question ID.

    contexts = _stored_contexts(record)
    actual = _metric_map(
        compute_evaluation_metrics(
            question=record["query"],
            answer=record["answer"],
            contexts=contexts,
            citations=record["citations"],
            latency_ms=record["latency_ms"],
            ground_truth=record.get("ground_truth"),
            expected_sources=record.get("expected_sources"),
        )
    )
    saved = {metric["metric_name"]: metric for metric in record["metrics"]}

    # This pins calculation to the actual question, answer, chunks, citations,
    # and timing, rather than a hand-entered score or valid-answer shortcut.
    for name in ("faithfulness", "answer_relevancy", "context_precision", "citation_correctness"):
        assert actual[name].status == "computed"
        assert actual[name].score == saved[name]["score"]
    assert actual["context_recall"].status == "not_applicable"
    assert actual["context_recall"].score is None
    assert actual["response_latency"].score == record["latency_ms"]


def test_poor_answer_cannot_become_perfect_from_existing_context_and_citation():
    record = json.loads(SUSPICIOUS_RECORD.read_text(encoding="utf-8"))
    metrics = _metric_map(
        compute_evaluation_metrics(
            question=record["query"],
            answer="The cafeteria serves lunch on Tuesdays.",
            contexts=_stored_contexts(record),
            citations=record["citations"],
            latency_ms=record["latency_ms"],
            ground_truth=None,
        )
    )
    assert metrics["faithfulness"].score < 1.0
    assert metrics["answer_relevancy"].score < 1.0
    assert not all(
        metrics[name].score == 1.0
        for name in ("faithfulness", "answer_relevancy", "context_precision", "citation_correctness")
    )


def test_exact_query_rejects_heading_only_relevance_for_a_plural_request():
    record = json.loads(FRESH_SINGLE_ITEM_RECORD.read_text(encoding="utf-8"))
    metrics = _metric_map(
        compute_evaluation_metrics(
            question=record["query"],
            answer=record["answer"],
            contexts=list(record["contexts"]),
            citations=record["citations"],
            latency_ms=record["latency_ms"],
            ground_truth=record.get("ground_truth"),
            expected_sources=record.get("expected_sources"),
        )
    )
    relevancy = metrics["answer_relevancy"]
    assert relevancy.status == "computed"
    assert relevancy.score == 0.5
    assert "1/2 minimum items" in relevancy.explanation
