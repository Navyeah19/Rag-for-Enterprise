"""Tests for deterministic RAG evaluation metrics."""

from __future__ import annotations

import inspect
import json
from concurrent.futures import Future
from pathlib import Path

from backend.services.evaluation_metrics import (
    aggregate_metric_results,
    compute_evaluation_metrics,
    score_answer_relevancy,
    score_citation_correctness,
    score_context_precision,
    score_context_recall,
    score_faithfulness,
    score_response_latency,
)
from backend.services.evaluation_service import (
    DATASET_FILENAME,
    EvaluationService,
    call_rag_like_user,
    capture_live_evaluation_artifacts,
    is_evaluation_artifact,
    schedule_live_evaluation,
)
from backend.services.evaluation_timing import capture_stage_timings, timing_span
from backend.services.ingestion_service import load_file


def test_faithfulness_produces_genuine_score_from_context_support():
    supported = score_faithfulness(
        "Aarav Sharma is employee EMP001.",
        ["Employee EMP001 is Aarav Sharma in the Engineering department."],
    )
    unsupported = score_faithfulness(
        "The cafeteria serves pizza on Fridays.",
        ["Employee EMP001 is Aarav Sharma in the Engineering department."],
    )
    assert supported.status == "computed"
    assert unsupported.status == "computed"
    assert 0.0 <= supported.score <= 1.0
    assert 0.0 <= unsupported.score <= 1.0
    assert supported.score > unsupported.score
    assert supported.score == supported.value
    assert "supported" in (supported.explanation or "").lower()


def test_answer_relevancy_produces_genuine_score():
    relevant = score_answer_relevancy(
        "Who is employee EMP001?",
        "Employee EMP001 is Aarav Sharma.",
    )
    irrelevant = score_answer_relevancy(
        "Who is employee EMP001?",
        "The printer on floor 4 is offline.",
    )
    assert relevant.status == "computed"
    assert irrelevant.status == "computed"
    assert relevant.score > irrelevant.score
    assert 0.0 <= irrelevant.score <= 1.0


def test_answer_relevancy_checks_list_shape_and_summary_length():
    list_answer = score_answer_relevancy(
        "List key project milestones", "The project milestones are kickoff and launch."
    )
    list_formatted = score_answer_relevancy(
        "List key project milestones", "- Key project milestones: kickoff\n- Project launch"
    )
    assert list_answer.score < list_formatted.score

    short_summary = score_answer_relevancy(
        "Summarize the employee handbook in 50 words", "The handbook sets workplace policies."
    )
    assert "outside the requested target range" in short_summary.explanation


def test_context_precision_produces_genuine_score():
    precise = score_context_precision(
        "Who is employee EMP001?",
        ["Employee EMP001 is Aarav Sharma.", "Unrelated cafeteria menu for Friday."],
    )
    none_relevant = score_context_precision(
        "Who is employee EMP001?",
        ["The office plants are watered weekly.", "Cafeteria pizza is served on Fridays."],
    )
    assert precise.status == "computed"
    assert none_relevant.status == "computed"
    assert precise.score > none_relevant.score
    assert none_relevant.score == 0.0


def test_context_precision_is_not_applicable_when_no_context_was_retrieved():
    result = score_context_precision("What is the policy?", [])
    assert result.status == "not_applicable"
    assert result.score is None


def test_shared_rag_timing_wrapper_returns_measured_spans():
    @capture_stage_timings
    def production_like_rag():
        with timing_span("retrieval_time"):
            sum(range(10000))
        with timing_span("generation_time"):
            sum(range(10000))
        return {"answer": "answer"}

    result = production_like_rag()
    assert result["timings"]["retrieval_time"] >= 0
    assert result["timings"]["generation_time"] >= 0


def test_context_recall_uses_ground_truth():
    high = score_context_recall(
        "Aarav Sharma is employee EMP001 in Engineering.",
        ["Employee EMP001 is Aarav Sharma. Department: Engineering."],
    )
    low = score_context_recall(
        "Aarav Sharma is employee EMP001 in Engineering.",
        ["Cafeteria hours are 11:30 to 14:00."],
    )
    assert high.status == "computed"
    assert low.status == "computed"
    assert high.score > low.score


def test_context_recall_is_not_applicable_without_ground_truth():
    missing = score_context_recall(None, ["Employee EMP001 is Aarav Sharma."])
    placeholder = score_context_recall("TO_BE_VERIFIED", ["Employee EMP001 is Aarav Sharma."])
    empty = score_context_recall("  ", ["Employee EMP001 is Aarav Sharma."])
    for result in (missing, placeholder, empty):
        assert result.status == "not_applicable"
        assert result.score is None
        assert result.value is None


def test_context_recall_is_not_applicable_without_retrieved_context():
    result = score_context_recall("EMP001 is Aarav Sharma.", [])
    assert result.status == "not_applicable"
    assert result.score is None


def test_citation_correctness_does_not_fabricate_scores():
    no_citations = score_citation_correctness([], ["Employee_Directory.xlsx: Aarav Sharma is EMP001."])
    assert no_citations.status == "not_applicable"
    assert no_citations.score is None

    supported = score_citation_correctness(
        ["Employee_Directory.xlsx"],
        ["Employee_Directory.xlsx: Aarav Sharma is EMP001."],
        answer="Aarav Sharma is EMP001.",
    )
    hallucinated = score_citation_correctness(
        ["Invented_Handbook.pdf"],
        ["Employee_Directory.xlsx: Aarav Sharma is EMP001."],
        answer="Aarav Sharma is EMP001.",
    )
    assert supported.status == "computed"
    assert hallucinated.status == "computed"
    assert supported.score == 1.0
    assert hallucinated.score == 0.0
    assert supported.score != hallucinated.score


def test_citation_correctness_requires_retrieved_context_even_with_source_metadata():
    result = score_citation_correctness(
        [{"filename": "security policy.pdf", "page": 1, "location": "Page 1"}],
        [],
        expected_sources=["security policy.pdf"],
    )
    assert result.status == "not_applicable"
    assert result.score is None


def test_citation_details_alone_cannot_validate_a_source_missing_from_context():
    result = score_citation_correctness(
        [{
            "filename": "security policy.pdf",
            "page": 1,
            "location": "Page 1",
            "chunk_text": "Security policy evidence that was not retrieved.",
        }],
        ["hr handbook.pdf: The handbook discusses workplace information security."],
        expected_sources=["security policy.pdf"],
        answer="The security policy establishes access requirements for authorized users.",
    )
    assert result.status == "computed"
    assert result.score == 0.0


def test_faithfulness_does_not_count_empty_claims_as_supported():
    result = score_faithfulness("...\n!!!", ["Security policy says use strong passwords."])
    assert result.status == "not_applicable"
    assert result.score is None


def test_missing_required_inputs_are_never_perfect_scores():
    faithfulness = score_faithfulness("A factual answer.", [])
    relevancy = score_answer_relevancy("What is security?", "")
    latency = score_response_latency(None)
    for result in (faithfulness, relevancy, latency):
        assert result.status == "not_applicable"
        assert result.score is None


def test_latency_uses_actual_measured_value():
    measured = 47.25
    result = score_response_latency(measured)
    assert result.status == "computed"
    assert result.score == measured
    assert result.value == measured
    assert "never estimated" not in (result.explanation or "").lower()
    assert "measured" in (result.explanation or "").lower()


def test_na_metrics_are_excluded_from_averages():
    metrics_a = compute_evaluation_metrics(
        question="Who is EMP001?",
        answer="Aarav Sharma is EMP001.",
        contexts=["Employee_Directory.xlsx: Employee EMP001 is Aarav Sharma."],
        citations=["Employee_Directory.xlsx"],
        latency_ms=10.0,
        ground_truth="Aarav Sharma is EMP001.",
    )
    metrics_b = compute_evaluation_metrics(
        question="Who is EMP001?",
        answer="Aarav Sharma is EMP001.",
        contexts=["Employee EMP001 is Aarav Sharma."],
        citations=[],
        latency_ms=30.0,
        ground_truth="TO_BE_VERIFIED",
    )
    records = [
        {"metrics": metrics_a, "latency_ms": 10.0},
        {"metrics": metrics_b, "latency_ms": 30.0},
    ]
    summary = aggregate_metric_results(records)
    by_name = {item["metric_name"]: item for item in summary["metrics"]}
    assert summary["total_questions"] == 2
    assert by_name["context_recall"]["not_applicable_count"] == 1
    assert by_name["context_recall"]["computed_count"] == 1
    recall = next(item for item in metrics_a if item.metric_name == "context_recall")
    assert by_name["context_recall"]["average_score"] == recall.score
    assert by_name["citation_correctness"]["not_applicable_count"] == 1
    assert by_name["citation_correctness"]["average_score"] == 1.0
    assert summary["average_response_latency"] == 20.0


def test_ground_truth_never_reaches_rag_callable(tmp_path):
    secret = "SECRET_GROUND_TRUTH_FOR_METRICS"
    dataset = {
        "questions": [
            {
                "id": "QGT",
                "category": "test",
                "question": "Who is employee EMP001?",
                "ground_truth": secret,
                "expected_sources": ["Employee_Directory.xlsx"],
                "difficulty": "easy",
            }
        ]
    }
    dataset_path = tmp_path / DATASET_FILENAME
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    captured: dict = {}

    def spy(question: str, *args, **kwargs):
        captured["question"] = question
        captured["args"] = args
        captured["kwargs"] = kwargs
        captured["all"] = (question, args, kwargs)
        return {
            "answer": "Aarav Sharma is EMP001.",
            "retrieved_contexts": ["Employee_Directory.xlsx: Employee EMP001 is Aarav Sharma."],
            "citations": ["Employee_Directory.xlsx"],
            "latency_ms": 15.0,
        }

    record = service.evaluate_benchmark_question(service.get_benchmark_question("QGT"), spy)
    assert secret not in str(captured)
    assert captured["question"] == "Who is employee EMP001?"
    assert "ground_truth" not in inspect.getsource(call_rag_like_user)
    recall = next(m for m in record.metrics if m.metric_name == "context_recall")
    assert recall.status == "computed"
    assert record.ground_truth == secret


def test_benchmark_and_live_evaluations_remain_separate(tmp_path):
    dataset_path = tmp_path / DATASET_FILENAME
    dataset_path.write_text(
        json.dumps(
            {
                "questions": [
                    {
                        "id": "Q001",
                        "category": "test",
                        "question": "Who is employee EMP001?",
                        "ground_truth": "Aarav Sharma is EMP001.",
                        "expected_sources": ["Employee_Directory.xlsx"],
                        "difficulty": "easy",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")

    def rag(question: str):
        return {
            "answer": "Aarav Sharma is EMP001.",
            "retrieved_contexts": ["Employee_Directory.xlsx: Employee EMP001 is Aarav Sharma."],
            "citations": ["Employee_Directory.xlsx"],
            "latency_ms": 11.0,
        }

    bench = service.evaluate_benchmark_question(service.load_benchmark_questions()[0], rag)
    live = service.evaluate_live(
        query="What is the cafeteria lunch special today?",
        generated_answer="The knowledge base does not list cafeteria specials.",
        retrieved_contexts=["hr handbook.pdf: Leave policy overview."],
        citations=[],
        latency_ms=9.0,
    )
    assert bench.evaluation_type == "benchmark"
    assert live.evaluation_type == "live"
    assert bench.record_id not in {r.record_id for r in service.list_live_records()}
    assert live.record_id not in {r.record_id for r in service.list_benchmark_records()}
    before = dataset_path.read_text(encoding="utf-8")
    assert "cafeteria lunch special" not in before


def test_live_evaluation_can_run_asynchronously(tmp_path):
    service = EvaluationService(
        dataset_path=tmp_path / DATASET_FILENAME,
        results_dir=tmp_path / "results",
    )
    (tmp_path / DATASET_FILENAME).write_text(json.dumps({"questions": []}), encoding="utf-8")
    future = service.evaluate_live_async(
        query="Who is EMP001?",
        generated_answer="Aarav Sharma is EMP001.",
        retrieved_contexts=["Employee_Directory.xlsx: Employee EMP001 is Aarav Sharma."],
        citations=["Employee_Directory.xlsx"],
        latency_ms=18.0,
    )
    assert isinstance(future, Future)
    record = future.result(timeout=5)
    assert record.evaluation_type == "live"
    by_name = {m.metric_name: m for m in record.metrics}
    assert by_name["faithfulness"].status == "computed"
    assert by_name["context_recall"].status == "not_applicable"
    assert by_name["context_precision"].status == "computed"
    service.shutdown()


def test_schedule_live_evaluation_does_not_raise(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.services.evaluation_service.evaluation_service.queue_live_evaluation",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert schedule_live_evaluation(query="x", generated_answer="y") is None


def test_queued_live_evaluation_persists_status_and_reference_na(tmp_path):
    service = EvaluationService(
        dataset_path=tmp_path / DATASET_FILENAME,
        results_dir=tmp_path / "results",
    )
    (tmp_path / DATASET_FILENAME).write_text(json.dumps({"questions": []}), encoding="utf-8")
    pending, future = service.queue_live_evaluation(
        query="Who is EMP001?",
        generated_answer="Aarav Sharma is EMP001.",
        retrieved_contexts=["Employee_Directory.xlsx: EMP001 Aarav Sharma"],
        citations=["Employee_Directory.xlsx"],
        latency_ms=18,
        request_id="req-test",
        conversation_id="conversation-test",
        timings={"retrieval_time": 7, "generation_time": 11, "total_time": 18},
    )
    assert pending.status == "evaluating"
    assert service.list_live_records()[0].status in {"evaluating", "completed"}
    complete = future.result(timeout=5)
    assert complete.status == "completed"
    assert complete.request_id == "req-test"
    assert complete.conversation_id == "conversation-test"
    assert {m.metric_name: m for m in complete.metrics}["context_recall"].status == "not_applicable"
    assert {m.metric_name: m for m in complete.metrics}["context_precision"].status == "computed"
    service.shutdown()


def test_evaluation_files_are_never_indexed(tmp_path):
    eval_pdf = Path(__file__).resolve().parents[1] / "Evaluation" / "Querya_New_Dataset_300_Test_Questions.pdf"
    assert is_evaluation_artifact(eval_pdf)
    try:
        load_file(eval_pdf)
        raised = False
    except ValueError as exc:
        raised = True
        assert "must not be embedded or indexed" in str(exc)
    assert raised is True


def test_existing_rag_callable_signature_unchanged():
    source = inspect.getsource(call_rag_like_user)
    assert "ground_truth" not in source
    assert "answer_fn(question)" in source


def test_generic_live_artifacts_cover_varied_query_and_retrieval_shapes(tmp_path):
    service = EvaluationService(
        dataset_path=tmp_path / DATASET_FILENAME,
        results_dir=tmp_path / "generic-results",
    )
    (tmp_path / DATASET_FILENAME).write_text(json.dumps({"questions": []}), encoding="utf-8")
    cases = [
        ("What does the leave policy say?", "The policy requires manager approval.", [{"documentName": "leave.pdf", "chunk_text": "Manager approval is required."}], ["leave.pdf"]),
        ("Who is EMP001?", "Aarav Sharma is EMP001.", [{"documentName": "employees.xlsx", "chunk_text": "EMP001: Aarav Sharma", "metadata": {"sheet": "Employees", "row": 2}}], ["employees.xlsx"]),
        ("Which project owns Apollo?", "Apollo is in the portfolio.", [{"documentName": "projects.pptx", "chunk_text": "Apollo project portfolio"}], ["projects.pptx"]),
        ("Compare the vendor and security requirements.", "The contract and security policy both require review.", [{"documentName": "vendor.docx", "chunk_text": "Contract review is required."}, {"documentName": "security.pdf", "chunk_text": "Security policy requires review."}], ["vendor.docx", "security.pdf"]),
        ("Show the project roster as a table.", "| Employee | Project |\n|---|---|\n| EMP001 | Apollo |", [{"documentName": "allocation.xlsx", "chunk_text": "| Employee | Project |\n| EMP001 | Apollo |"}], ["allocation.xlsx"]),
        ("Summarize the incident timeline.", "The incident was reported and then resolved.", [{"documentName": "incidents.csv", "chunk_text": "Reported at 09:00."}, {"documentName": "incidents.csv", "chunk_text": "Resolved at 10:00."}], ["incidents.csv"]),
        ("Where is the assembly point?", "It is beside the east exit.", [{"documentName": "floor.png", "chunk_text": "Assembly point beside east exit."}], ["floor.png"]),
        ("What is the vendor term?", "The context does not state a term.", [{"documentName": "vendor.docx", "chunk_text": "The vendor contact is available."}], []),
        ("List the SRS constraints.", "The SRS lists two constraints.", [{"documentName": "srs.docx", "chunk_text": "Two system constraints are listed."}], ["srs.docx"]),
        ("What was the unrecorded event?", "I couldn't find this information in the enterprise knowledge base.", [], []),
    ]

    completed = []
    for index, (query, answer, contexts, citations) in enumerate(cases):
        response = {
            "answer": answer,
            "retrieved_contexts": contexts,
            "citations": citations,
            "timings": {"retrieval_time": 10.0 + index, "generation_time": 20.0 + index},
            "retrieval_context_text": "\n".join(item["chunk_text"] for item in contexts),
        }
        artifact = capture_live_evaluation_artifacts(
            query=query,
            response=response,
            response_latency_ms=35.0 + index,
            request_id=f"request-{index}",
            conversation_id="generic-conversation",
        )
        pending, future = service.queue_live_evaluation(artifact=artifact)
        assert pending.status == "evaluating"
        record = future.result(timeout=5)
        assert record.status == "completed"
        assert record.query == query
        assert record.answer == answer
        assert record.generated_answer == answer
        assert record.evaluation_id == record.record_id
        assert record.metric_results == record.metrics
        assert record.retrieved_contexts == contexts
        assert record.retrieval_context_text == response["retrieval_context_text"]
        assert bool(record.source_metadata) == bool(contexts)
        assert record.citations == citations
        assert record.ground_truth is None
        assert record.retrieval_latency_ms == 10.0 + index
        assert record.generation_latency_ms == 20.0 + index
        assert record.response_latency_ms == 35.0 + index
        by_name = {metric.metric_name: metric for metric in record.metrics}
        assert by_name["context_recall"].status == "not_applicable"
        assert by_name["context_precision"].status == ("computed" if contexts else "not_applicable")
        assert by_name["citation_correctness"].status == ("computed" if citations else "not_applicable")
        if not contexts and not citations:
            assert by_name["faithfulness"].status == "not_applicable"
        completed.append(record)

    persisted = service.list_live_records()
    assert len(persisted) == len(cases)
    assert {record.record_id for record in persisted} == {record.record_id for record in completed}
    assert persisted[0].record_id == completed[-1].record_id
    service.shutdown()


def test_live_artifact_records_cache_hit_without_claiming_retrieval_timings():
    artifact = capture_live_evaluation_artifacts(
        query="What is the security policy?",
        response={
            "answer": "The cached answer.",
            "agent_action": "semantic_cache_hit",
            "cache_status": "hit",
            "cache_similarity": 0.98,
            "retrieved_contexts": [{"filename": "security.pdf", "chunk_text": "Security evidence."}],
            "citations": ["security.pdf"],
            "timings": {"cache_lookup_time": 3.1},
        },
        response_latency_ms=43.0,
    )

    assert artifact.cache_status == "hit"
    assert artifact.cache_similarity == 0.98
    assert artifact.retrieval_latency_ms is None
    assert artifact.generation_latency_ms is None
    assert artifact.response_latency_ms == 43.0
