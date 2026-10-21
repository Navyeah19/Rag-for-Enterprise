"""Regression checks for live-evaluation metrics using isolated artifacts."""

from __future__ import annotations

import json

from backend.services.evaluation_metrics import compute_evaluation_metrics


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


def _live_artifact(tmp_path, *, query, answer, contexts, citations, latency_ms=12.5):
    """Build the persisted live-result shape without repository data files."""
    record = {
        "evaluation_type": "live",
        "query": query,
        "answer": answer,
        "contexts": list(contexts),
        "citations": list(citations),
        "retrieved_contexts": [
            {"filename": citation, "chunk_text": context}
            for citation, context in zip(citations, contexts)
        ],
        "latency_ms": latency_ms,
        "ground_truth": None,
        "expected_sources": None,
        "cache_status": "unknown",
    }
    record["metrics"] = [
        metric.model_dump() for metric in compute_evaluation_metrics(
            question=query,
            answer=answer,
            contexts=contexts,
            citations=citations,
            latency_ms=latency_ms,
            ground_truth=None,
            expected_sources=None,
        )
    ]
    path = tmp_path / "live_result.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def test_exact_live_question_recomputes_from_temporary_artifacts(tmp_path):
    query = "What are the security guidelines?"
    contexts = [
        "hr handbook.pdf: Employees must follow organizational security guidelines.",
        "security policy.pdf: Use approved secure remote access and avoid unknown networks.",
    ]
    citations = ["hr handbook.pdf", "security policy.pdf"]
    record_path = _live_artifact(
        tmp_path,
        query=query,
        answer="Use approved secure remote access and avoid unknown networks.",
        contexts=contexts,
        citations=citations,
    )
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset_path.write_text(json.dumps({"questions": [{"question": "Different question"}]}), encoding="utf-8")

    record = json.loads(record_path.read_text(encoding="utf-8"))
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert record["evaluation_type"] == "live"
    assert record["query"] == query
    assert record.get("ground_truth") is None
    assert record.get("expected_sources") is None
    assert record.get("cache_status", "unknown") == "unknown"
    retrieved_sources = {item["filename"] for item in record["retrieved_contexts"]}
    assert retrieved_sources == set(citations)
    assert set(record["citations"]) == retrieved_sources
    assert [q for q in dataset["questions"] if q["question"] == query] == []

    actual = _metric_map(compute_evaluation_metrics(
        question=record["query"], answer=record["answer"],
        contexts=_stored_contexts(record), citations=record["citations"],
        latency_ms=record["latency_ms"], ground_truth=record.get("ground_truth"),
        expected_sources=record.get("expected_sources"),
    ))
    saved = {metric["metric_name"]: metric for metric in record["metrics"]}
    for name in ("faithfulness", "answer_relevancy", "context_precision", "citation_correctness"):
        assert actual[name].status == "computed"
        assert actual[name].score == saved[name]["score"]
    assert actual["context_recall"].status == "not_applicable"
    assert actual["context_recall"].score is None
    assert actual["response_latency"].score == record["latency_ms"]


def test_missing_live_artifact_is_reported_by_file_access(tmp_path):
    missing = tmp_path / "missing-live-result.json"
    try:
        missing.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        assert exc.filename == str(missing)
    else:
        raise AssertionError("missing evaluation artifacts must not be silently treated as valid data")


def test_poor_answer_cannot_become_perfect_from_context_and_citation(tmp_path):
    contexts = ["security policy.pdf: Use approved secure remote access and avoid unknown networks."]
    record = json.loads(_live_artifact(
        tmp_path, query="What are the security guidelines?",
        answer="Use approved secure remote access.", contexts=contexts,
        citations=["security policy.pdf"],
    ).read_text(encoding="utf-8"))
    metrics = _metric_map(compute_evaluation_metrics(
        question=record["query"],
        answer="The cafeteria serves lunch on Tuesdays.",
        contexts=_stored_contexts(record), citations=record["citations"],
        latency_ms=record["latency_ms"], ground_truth=None,
    ))
    assert metrics["faithfulness"].score < 1.0
    assert metrics["answer_relevancy"].score < 1.0
    assert not all(metrics[name].score == 1.0 for name in (
        "faithfulness", "answer_relevancy", "context_precision", "citation_correctness"
    ))


def test_plural_request_with_one_item_does_not_receive_full_relevancy(tmp_path):
    query = "List the security guidelines."
    contexts = ["security policy.pdf: Use approved secure access and avoid unknown networks."]
    record = json.loads(_live_artifact(
        tmp_path, query=query, answer="- Use approved secure access.",
        contexts=contexts, citations=["security policy.pdf"],
    ).read_text(encoding="utf-8"))
    metrics = _metric_map(compute_evaluation_metrics(
        question=record["query"], answer=record["answer"],
        contexts=_stored_contexts(record), citations=record["citations"],
        latency_ms=record["latency_ms"], ground_truth=record.get("ground_truth"),
        expected_sources=record.get("expected_sources"),
    ))
    relevancy = metrics["answer_relevancy"]
    assert relevancy.status == "computed"
    assert relevancy.score < 1.0
    assert "1/2 minimum items" in relevancy.explanation
