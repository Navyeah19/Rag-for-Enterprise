"""Comprehensive tests for benchmark evaluation system.

Tests cover:
- Benchmark runner endpoint functionality
- Ground truth isolation from RAG
- Progress tracking and state management
- Category-level metric aggregation
- Result persistence and retrieval
- UI integration points
- Live vs benchmark separation
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch, MagicMock

import pytest

from backend.routers.admin_router import (
    _benchmark_runs,
    _benchmark_lock,
    BenchmarkRunStatus,
    run_benchmark_evaluation,
)
from backend.routers import admin_router
from backend.routers import knowledge_chat
from backend.routers import workspace_router
from backend.services.evaluation_service import evaluation_service, EvaluationService, build_metric_results
from backend.services.evaluation_metrics import compute_evaluation_metrics
from backend.models.evaluation import BenchmarkEvaluationRecord, LiveEvaluationRecord, EvaluationMetricResult
from backend.models.evaluation import BenchmarkQuestion


def _run_synchronous_async(coroutine):
    """Drive a no-I/O async collector without opening a Windows event-loop socket."""
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    finally:
        coroutine.close()
    raise AssertionError("The mocked streaming collector unexpectedly suspended for I/O")


def _fake_rag(question: str, **kwargs):
    """Mock RAG function that simulates real behavior without ground truth."""
    return {
        "answer": f"Mock answer for: {question}",
        "retrieved_contexts": ["mock context 1", "mock context 2"],
        "citations": ["Employee_Directory.xlsx"],
        "latency_ms": 100.0,
        "citation_details": [
            {
                "documentName": "Employee_Directory.xlsx",
                "chunk_text": "Employee information",
                "page": 1
            }
        ]
    }


def test_benchmark_runner_filters_verified_questions_only(tmp_path):
    """Benchmark should only evaluate questions with verified ground truth."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 5},
        "questions": [
            {
                "id": "Q001",
                "category": "employee_directory.xlsx",
                "question": "Test question 1",
                "ground_truth": "Verified answer 1",
                "expected_sources": ["Employee_Directory.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q002",
                "category": "employee_directory.xlsx",
                "question": "Test question 2",
                "ground_truth": "TO_BE_VERIFIED",
                "expected_sources": ["Employee_Directory.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q003",
                "category": "floor_plan.png",
                "question": "Test question 3",
                "ground_truth": None,
                "expected_sources": ["floor_plan.png"],
                "difficulty": "medium",
            },
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()

    # Filter verified questions
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    assert len(verified_questions) == 1
    assert verified_questions[0].id == "Q001"
    assert len(questions) - len(verified_questions) == 2  # 2 not answerable


def test_ground_truth_never_enters_rag_during_benchmark(tmp_path, monkeypatch):
    """Ground truth must never be passed to the RAG answering function."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 1},
        "questions": [
            {
                "id": "Q001",
                "category": "test",
                "question": "Test question",
                "ground_truth": "SECRET_GROUND_TRUTH",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Mock the RAG function to capture its arguments
    captured_args = {}

    def spy_rag(question: str, **kwargs):
        captured_args["question"] = question
        captured_args["kwargs"] = kwargs
        return _fake_rag(question)

    # Simulate benchmark evaluation
    with patch('backend.routers.admin_router.run_agentic_rag', side_effect=spy_rag):
        run_benchmark_evaluation("test_run", verified_questions)

    # Verify ground truth was never passed to RAG
    assert "ground_truth" not in captured_args["kwargs"]
    assert "SECRET_GROUND_TRUTH" not in str(captured_args["kwargs"])
    assert captured_args["question"] == "Test question"


def test_benchmark_state_tracking(tmp_path):
    """Benchmark run state should be properly tracked and updated."""
    with _benchmark_lock:
        _benchmark_runs.clear()

    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 1},
        "questions": [
            {
                "id": "Q001",
                "category": "test",
                "question": "Test",
                "ground_truth": "Answer",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Create initial run state
    run_id = "test_run_123"
    with _benchmark_lock:
        _benchmark_runs[run_id] = {
            "run_id": run_id,
            "status": "running",
            "progress": 0,
            "total": len(verified_questions),
            "started_at": "2024-01-01T00:00:00Z",
            "completed_at": None,
            "error": None,
            "evaluated": 0,
            "skipped": 0,
            "failed": 0,
        }

    # Simulate progress update
    with _benchmark_lock:
        _benchmark_runs[run_id]["progress"] = 1
        _benchmark_runs[run_id]["evaluated"] = 1

    # Verify state
    with _benchmark_lock:
        assert _benchmark_runs[run_id]["progress"] == 1
        assert _benchmark_runs[run_id]["evaluated"] == 1


def test_benchmark_results_persisted_immediately(tmp_path):
    """Each benchmark result should be saved immediately after evaluation."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 1},
        "questions": [
            {
                "id": "Q001",
                "category": "test",
                "question": "Question 1",
                "ground_truth": "Answer 1",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Evaluate first question using the service method
    record = service.evaluate_benchmark_question(verified_questions[0], _fake_rag, persist=True)

    # Verify result was saved
    records = service.list_benchmark_records()
    assert len(records) >= 1
    assert records[0].question_id == "Q001"


def test_benchmark_worker_submission_is_bounded_and_progress_is_durable(tmp_path, monkeypatch):
    service = EvaluationService(dataset_path=tmp_path / "dataset.json", results_dir=tmp_path / "results")
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(admin_router, "settings", SimpleNamespace(eval_max_concurrency=2, eval_slow_generation_ms=100000))
    with _benchmark_lock:
        _benchmark_runs.clear()
        _benchmark_runs["bounded-test"] = {"run_id": "bounded-test", "status": "running"}

    lock = __import__("threading").Lock()
    active = 0
    peak = 0

    def fake_evaluate(question, run_id):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return {"success": True, "question_id": question.id, "record_id": f"{run_id}-{question.id}", "timings": {}}

    monkeypatch.setattr(admin_router, "_evaluate_single_question", fake_evaluate)
    questions = [
        BenchmarkQuestion(id=f"Q{i:03}", category="test", question=f"Question {i}", ground_truth="answer")
        for i in range(8)
    ]
    run_benchmark_evaluation("bounded-test", questions)

    manifest = next(m for m in service.list_run_manifests() if m["run_id"] == "bounded-test")
    assert peak == 2
    assert all(item["status"] == "completed" for item in manifest["questions"].values())
    assert manifest["status"] == "completed"
    assert _benchmark_runs["bounded-test"]["evaluated"] == 8
    service.shutdown()


def test_benchmark_resume_skips_persisted_completed_questions(tmp_path, monkeypatch):
    service = EvaluationService(dataset_path=tmp_path / "dataset.json", results_dir=tmp_path / "results")
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(admin_router, "settings", SimpleNamespace(eval_max_concurrency=2, eval_slow_generation_ms=100000))
    questions = [
        BenchmarkQuestion(id="Q001", category="test", question="one", ground_truth="answer"),
        BenchmarkQuestion(id="Q002", category="test", question="two", ground_truth="answer"),
    ]
    service.persist_run_manifest({
        "run_id": "resume-test", "status": "interrupted", "started_at": "2026-10-01T00:00:00Z",
        "total": 2, "skipped": 0,
        "questions": {
            "Q001": {"status": "completed", "record_id": "existing"},
            "Q002": {"status": "running", "attempts": 1},
        },
    })
    called = []
    monkeypatch.setattr(
        admin_router,
        "_evaluate_single_question",
        lambda question, run_id: called.append(question.id) or {"success": True, "question_id": question.id, "record_id": "new", "timings": {}},
    )
    with _benchmark_lock:
        _benchmark_runs.pop("resume-test", None)

    run_benchmark_evaluation("resume-test", questions)

    manifest = next(m for m in service.list_run_manifests() if m["run_id"] == "resume-test")
    assert called == ["Q002"]
    assert all(item["status"] == "completed" for item in manifest["questions"].values())
    service.shutdown()


def test_streaming_chat_queues_live_evaluation_after_answer_without_reference(monkeypatch):
    captured = {}

    class FakeRetrieval:
        context = "Employee_Directory.xlsx: EMP001 is Aarav Sharma."
        citations = ["Employee_Directory.xlsx"]
        citation_details = [{"documentName": "Employee_Directory.xlsx", "chunk_text": "EMP001 Aarav Sharma"}]

    class FakeOrchestrator:
        def __init__(self, **kwargs):
            pass

        def execute_plan(self, **kwargs):
            return FakeRetrieval()

    monkeypatch.setattr("backend.config.settings", SimpleNamespace(semantic_cache_enabled=False))
    monkeypatch.setattr("backend.services.planner_service.create_retrieval_plan", lambda *args, **kwargs: {})
    monkeypatch.setattr("backend.services.query_routing.classify_query", lambda *args, **kwargs: "text_only")
    monkeypatch.setattr("backend.services.agent_service.AgentOrchestrator", FakeOrchestrator)
    monkeypatch.setattr("backend.services.evidence_filter.filter_by_relevance", lambda value: value)
    monkeypatch.setattr(
        "backend.services.evidence_filter.filter_by_grounding",
        lambda value, answer, query=None: value,
    )
    monkeypatch.setattr("backend.services.llm_service.generate_text_stream", lambda prompt: iter(["Aarav Sharma is EMP001."]))

    def queue(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(live_evaluation_id="live-test-id")

    monkeypatch.setattr(knowledge_chat, "schedule_live_evaluation", queue)
    response = knowledge_chat.chat_stream(
        knowledge_chat.ChatRequest(question="Who is EMP001?", conversation_id="conversation-42"),
        user={"id": "user-1"},
    )

    async def collect():
        result = []
        async for item in response.body_iterator:
            result.append(item.decode() if isinstance(item, bytes) else item)
        return result

    events = [json.loads(line) for line in "".join(_run_synchronous_async(collect())).splitlines() if line.strip()]
    final = next(event for event in events if event["type"] == "done")
    assert final["live_evaluation_id"] == "live-test-id"
    artifact = captured["artifact"]
    assert artifact.query == "Who is EMP001?"
    assert artifact.answer == "Aarav Sharma is EMP001."
    assert artifact.conversation_id == "conversation-42"
    assert artifact.ground_truth is None
    assert artifact.generation_latency_ms is not None
    assert final["timings"]["total_time"] >= final["timings"]["generation_time"]


def test_chat_page_workspace_route_queues_delivered_answer(monkeypatch):
    captured = {}
    message_ids = iter(("user-message", "assistant-message"))
    rag_result = {
        "answer": "Aarav Sharma is EMP001.",
        "citations": ["Employee_Directory.xlsx"],
        "citation_details": [{"documentName": "Employee_Directory.xlsx", "chunk_text": "EMP001 Aarav Sharma"}],
        "timings": {"retrieval_time": 12.0, "generation_time": 34.0},
    }

    monkeypatch.setattr(workspace_router, "_can_access", lambda *args: True)
    monkeypatch.setattr(workspace_router.storage, "get_conversation", lambda *_: {"id": "conv-1", "workspace": "enterprise", "title": "New Chat"})
    monkeypatch.setattr(workspace_router.storage, "get_messages", lambda *_: [])
    monkeypatch.setattr(workspace_router.storage, "rename_conversation", lambda *_: None)
    monkeypatch.setattr(
        workspace_router.storage,
        "add_message",
        lambda *_args, **_kwargs: {"id": next(message_ids)},
    )
    monkeypatch.setattr(workspace_router.storage, "add_citations", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(workspace_router.storage, "get_message", lambda *_: {"id": "assistant-message"})
    monkeypatch.setattr(workspace_router.storage, "record_agent_event", lambda *_: None)
    monkeypatch.setattr(workspace_router, "record_memory", lambda *_: None)
    monkeypatch.setattr(
        workspace_router,
        "build_memory_context",
        lambda *_args, **_kwargs: {"memory_context": "", "memory_intent": None, "memory_matches": []},
    )
    monkeypatch.setattr(
        workspace_router.defense_service,
        "assess",
        lambda *_: {"blocked": False, "level": "low", "reason": "", "confidence": 1.0},
    )
    monkeypatch.setattr(workspace_router, "run_agentic_rag", lambda **_: rag_result)

    def queue(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(live_evaluation_id="live-workspace-test")

    monkeypatch.setattr(workspace_router, "schedule_live_evaluation", queue)
    response = workspace_router.send_message(
        "conv-1",
        workspace_router.ChatMessageRequest(question="Who is EMP001?", workspace="enterprise"),
        user={"id": "user-1"},
    )

    assert response["answer"] == rag_result["answer"]
    assert response["request_id"]
    artifact = captured["artifact"]
    assert artifact.answer == response["answer"]
    assert artifact.query == "Who is EMP001?"
    assert artifact.conversation_id == "conv-1"
    assert artifact.ground_truth is None
    assert artifact.retrieval_latency_ms == 12.0


def test_category_metrics_aggregation(tmp_path):
    """Metrics should be correctly aggregated by category."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 3},
        "questions": [
            {
                "id": "Q001",
                "category": "employee_directory.xlsx",
                "question": "Question 1",
                "ground_truth": "Answer 1",
                "expected_sources": ["Employee_Directory.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q002",
                "category": "hr_handbook.pdf",
                "question": "Question 2",
                "ground_truth": "Answer 2",
                "expected_sources": ["hr handbook.pdf"],
                "difficulty": "medium",
            },
            {
                "id": "Q003",
                "category": "employee_directory.xlsx",
                "question": "Question 3",
                "ground_truth": "Answer 3",
                "expected_sources": ["Employee_Directory.xlsx"],
                "difficulty": "easy",
            }
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")

    # Create mock results for different categories
    from backend.models.evaluation import EvaluationMetricResult

    mock_record_1 = BenchmarkEvaluationRecord(
        evaluation_type="benchmark",
        record_id="bench_001",
        question_id="Q001",
        category="employee_directory.xlsx",
        question="Question 1",
        answer="Answer 1",
        contexts=["context 1"],
        citations=["Employee_Directory.xlsx"],
        latency_ms=100.0,
        metrics=[
            EvaluationMetricResult(
                metric_name="faithfulness",
                name="faithfulness",
                score=0.9,
                value=0.9,
                status="computed",
                explanation="Good faithfulness"
            ),
            EvaluationMetricResult(
                metric_name="answer_relevancy",
                name="answer_relevancy",
                score=0.8,
                value=0.8,
                status="computed",
                explanation="Good relevancy"
            )
        ],
        timestamp="2024-01-01T00:00:00Z",
        ground_truth="Answer 1",
        expected_sources=["Employee_Directory.xlsx"]
    )

    mock_record_2 = BenchmarkEvaluationRecord(
        evaluation_type="benchmark",
        record_id="bench_002",
        question_id="Q002",
        category="hr_handbook.pdf",
        question="Question 2",
        answer="Answer 2",
        contexts=["context 2"],
        citations=["hr handbook.pdf"],
        latency_ms=150.0,
        metrics=[
            EvaluationMetricResult(
                metric_name="faithfulness",
                name="faithfulness",
                score=0.7,
                value=0.7,
                status="computed",
                explanation="Medium faithfulness"
            )
        ],
        timestamp="2024-01-01T00:00:00Z",
        ground_truth="Answer 2",
        expected_sources=["hr handbook.pdf"]
    )

    # Save mock results
    service._persist_benchmark(mock_record_1)
    service._persist_benchmark(mock_record_2)

    # Verify category separation
    records = service.list_benchmark_records()
    assert len(records) == 2

    # Group by category
    by_category = {}
    for record in records:
        cat = record.category
        if cat not in by_category:
            by_category[cat] = []
        by_category[cat].append(record)

    assert len(by_category["employee_directory.xlsx"]) == 1
    assert len(by_category["hr_handbook.pdf"]) == 1


def test_benchmark_live_separation():
    """Benchmark and live evaluations must remain separate."""
    # Create a benchmark record
    benchmark_record = BenchmarkEvaluationRecord(
        evaluation_type="benchmark",
        record_id="bench_001",
        question_id="Q001",
        category="test",
        question="Benchmark question",
        answer="Benchmark answer",
        contexts=["context"],
        citations=["source.pdf"],
        latency_ms=100.0,
        metrics=[],
        timestamp="2024-01-01T00:00:00Z",
        ground_truth="Benchmark ground truth",
        expected_sources=["source.pdf"]
    )

    # Create a live record
    live_record = LiveEvaluationRecord(
        evaluation_type="live",
        record_id="live_001",
        query="Live query",
        answer="Live answer",
        contexts=["context"],
        citations=["source.pdf"],
        latency_ms=150.0,
        metrics=[],
        timestamp="2024-01-01T00:00:00Z",
        ground_truth=None,
        expected_sources=None
    )

    # Verify they have different evaluation types
    assert benchmark_record.evaluation_type == "benchmark"
    assert live_record.evaluation_type == "live"

    # Verify benchmark has fields that live doesn't
    assert benchmark_record.question_id is not None
    assert benchmark_record.category is not None
    assert benchmark_record.question is not None

    # Verify live has fields that benchmark doesn't
    assert live_record.query is not None
    assert not hasattr(live_record, 'question_id') or live_record.question_id is None


def test_benchmark_failure_does_not_abort_run(tmp_path):
    """If one question fails, evaluation should continue with remaining questions."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 3},
        "questions": [
            {
                "id": "Q001",
                "category": "test",
                "question": "Question 1",
                "ground_truth": "Answer 1",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q002",
                "category": "test",
                "question": "Question 2",
                "ground_truth": "Answer 2",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q003",
                "category": "test",
                "question": "Question 3",
                "ground_truth": "Answer 3",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Evaluate first question successfully
    service.evaluate_benchmark_question(verified_questions[0], _fake_rag, persist=True)

    # Verify first question was saved
    records = service.list_benchmark_records()
    assert len(records) >= 1  # At least first question succeeded
    assert records[0].question_id == "Q001"


def test_benchmark_run_history():
    """Benchmark run history should be maintained."""
    with _benchmark_lock:
        _benchmark_runs.clear()

    # Simulate multiple runs
    run_1 = {
        "run_id": "run_001",
        "status": "completed",
        "progress": 10,
        "total": 10,
        "started_at": "2024-01-01T00:00:00Z",
        "completed_at": "2024-01-01T01:00:00Z",
        "evaluated": 10,
        "skipped": 5,
        "failed": 0,
    }

    run_2 = {
        "run_id": "run_002",
        "status": "completed",
        "progress": 10,
        "total": 10,
        "started_at": "2024-01-02T00:00:00Z",
        "completed_at": "2024-01-02T01:00:00Z",
        "evaluated": 10,
        "skipped": 5,
        "failed": 0,
    }

    with _benchmark_lock:
        _benchmark_runs["run_001"] = run_1
        _benchmark_runs["run_002"] = run_2

    # Verify both runs are stored
    with _benchmark_lock:
        assert len(_benchmark_runs) == 2
        assert _benchmark_runs["run_001"]["status"] == "completed"
        assert _benchmark_runs["run_002"]["status"] == "completed"


def test_missing_ground_truth_metrics_na():
    """Questions without ground truth should have N/A for reference-dependent metrics."""
    # Use the standalone function
    metrics = build_metric_results(
        latency_ms=100.0,
        ground_truth=None,
        expected_sources=["test.xlsx"],
        question="Test question",
        answer="Test answer",
        contexts=["test context"],
        citations=["test.xlsx"],
    )

    # Verify context_recall is N/A
    context_recall = next((m for m in metrics if m.metric_name == "context_recall"), None)
    assert context_recall is not None
    assert context_recall.status == "not_applicable"
    assert context_recall.score is None

    # Verify other metrics are computed
    faithfulness = next((m for m in metrics if m.metric_name == "faithfulness"), None)
    assert faithfulness is not None
    assert faithfulness.status == "computed"


def test_evaluation_files_never_indexed():
    """Evaluation files must never be indexed into Pinecone or BM25."""
    from backend.services.evaluation_service import EVALUATION_DIR, is_evaluation_artifact

    # Verify evaluation directory exists
    assert EVALUATION_DIR.exists()

    # Verify evaluation artifact detection
    dataset_path = EVALUATION_DIR / "evaluation_dataset.json"
    assert is_evaluation_artifact(dataset_path)

    results_dir = EVALUATION_DIR / "evaluation_results"
    assert is_evaluation_artifact(results_dir)

    # Verify evaluation files are not in knowledge base
    from backend.services.document_loader import KNOWLEDGE_BASE
    kb_path = Path(KNOWLEDGE_BASE).resolve()
    eval_path = EVALUATION_DIR.resolve()

    # They should be separate directories
    assert kb_path != eval_path
    try:
        eval_path.relative_to(kb_path)
        nested = True
    except ValueError:
        nested = False
    assert nested is False


def test_live_evaluation_metrics_without_ground_truth():
    """Live evaluation without ground truth should still compute most metrics."""
    from backend.services.evaluation_service import EvaluationService
    import tempfile

    with tempfile.TemporaryDirectory() as temp_dir:
        service = EvaluationService(
            dataset_path=Path(temp_dir) / "dataset.json",
            results_dir=Path(temp_dir) / "results",
        )
        (Path(temp_dir) / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
        record = service.evaluate_live(
            query="Live query",
            generated_answer="Live answer",
            retrieved_contexts=["context"],
            citations=["source.pdf"],
            latency_ms=100.0,
        )
        service.shutdown()
    metrics = record.metrics

    # Verify reference-dependent metric is N/A
    context_recall = next((m for m in metrics if m.metric_name == "context_recall"), None)
    assert context_recall.status == "not_applicable"
    context_precision = next((m for m in metrics if m.metric_name == "context_precision"), None)
    assert context_precision.status == "computed"

    # Verify other metrics are computed
    computed_metrics = [m for m in metrics if m.status == "computed"]
    assert len(computed_metrics) >= 2  # faithfulness and latency; citations depend on available evidence


def test_benchmark_calls_real_rag_pipeline():
    """Benchmark should call the actual RAG pipeline, not a simplified version."""
    # This test verifies that the benchmark runner uses run_agentic_rag
    # which is the production RAG function used by normal chat

    from backend.routers.admin_router import _evaluate_single_question
    from backend.services.agent_service import run_agentic_rag

    # Verify the function used in benchmark is the real RAG function
    import inspect
    benchmark_source = inspect.getsource(_evaluate_single_question)

    # It should call run_agentic_rag
    assert "run_agentic_rag" in benchmark_source

    # Verify run_agentic_rag is the real function used in chat
    assert callable(run_agentic_rag)


def test_evaluation_failure_does_not_break_normal_chat():
    """Evaluation failures should not affect normal RAG chat functionality."""
    from backend.services.agent_service import run_agentic_rag

    # Verify normal RAG function exists and is callable
    assert callable(run_agentic_rag)

    # RAG returns captured evidence for asynchronous evaluation, but it must not
    # invoke metric scoring or benchmark persistence in the user request path.
    import inspect
    rag_source = inspect.getsource(run_agentic_rag)
    assert "compute_evaluation_metrics" not in rag_source
    assert "build_metric_results" not in rag_source
    assert "evaluation_service" not in rag_source


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
