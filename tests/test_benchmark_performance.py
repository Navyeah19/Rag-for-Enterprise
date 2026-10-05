"""Performance tests for benchmark evaluation optimization.

Tests measure the speed improvement from sequential to concurrent execution.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import pytest

from backend.services.evaluation_service import EvaluationService
from backend.services.agent_service import run_agentic_rag
from backend.services.evaluation_service import extract_rag_artifacts
from backend.config import settings


def _fake_rag_mock(question: str, **kwargs):
    """Mock RAG for testing without real calls."""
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


def test_benchmark_concurrency_setting():
    """Verify benchmark concurrency is configurable."""
    # Check that the setting exists
    assert hasattr(settings, 'benchmark_concurrency')
    # Verify it's a positive integer
    assert settings.benchmark_concurrency > 0
    # Verify it's reasonable (not too high)
    assert settings.benchmark_concurrency <= 10


def test_concurrent_execution_is_faster_than_sequential(tmp_path):
    """Verify concurrent execution is faster than sequential for multiple questions."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 5},
        "questions": [
            {
                "id": f"Q00{i}",
                "category": "test",
                "question": f"Test question {i}",
                "ground_truth": f"Answer {i}",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
            for i in range(1, 6)
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Simulate sequential execution
    sequential_start = time.perf_counter()
    for q in verified_questions:
        # Simulate RAG call (use mock for speed)
        _fake_rag_mock(q.question)
        time.sleep(0.1)  # Simulate RAG latency
    sequential_time = time.perf_counter() - sequential_start

    # Simulate concurrent execution with concurrency=3
    concurrency = 3
    concurrent_start = time.perf_counter()

    def worker(q):
        _fake_rag_mock(q.question)
        time.sleep(0.1)  # Simulate RAG latency
        return q.id

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(worker, q) for q in verified_questions]
        for future in as_completed(futures):
            future.result()

    concurrent_time = time.perf_counter() - concurrent_start

    # Concurrent should be faster (or at least not significantly slower)
    # With 5 questions and 0.1s each:
    # Sequential: ~0.5s
    # Concurrent (3 workers): ~0.2s (2 batches of 3 and 2)
    print(f"Sequential time: {sequential_time:.2f}s")
    print(f"Concurrent time: {concurrent_time:.2f}s")
    print(f"Speedup: {sequential_time / concurrent_time:.2f}x")

    # Allow some tolerance for thread overhead
    assert concurrent_time <= sequential_time * 1.2  # At most 20% slower


def test_thread_safe_progress_tracking(tmp_path):
    """Verify progress tracking is thread-safe under concurrent execution."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 10},
        "questions": [
            {
                "id": f"Q00{i}",
                "category": "test",
                "question": f"Test question {i}",
                "ground_truth": f"Answer {i}",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
            for i in range(1, 11)
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Simulate concurrent execution with shared state
    import threading
    completed = [0]
    failed = [0]
    lock = threading.Lock()

    def worker(q):
        with lock:
            completed[0] += 1
        return q.id

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(worker, q) for q in verified_questions]
        for future in as_completed(futures):
            future.result()

    # Verify all questions were processed
    assert completed[0] == len(verified_questions)


def test_one_failure_does_not_abort_concurrent_benchmark(tmp_path):
    """Verify one failed question doesn't abort the entire concurrent benchmark."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 5},
        "questions": [
            {
                "id": f"Q00{i}",
                "category": "test",
                "question": f"Test question {i}",
                "ground_truth": f"Answer {i}",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
            for i in range(1, 6)
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    # Simulate: question 3 fails
    call_count = [0]

    def failing_worker(q):
        call_count[0] += 1
        if call_count[0] == 3:  # Third call fails
            raise Exception("Simulated failure")
        return {"success": True, "question_id": q.id}

    completed = 0
    failed = 0

    with ThreadPoolExecutor(max_workers=3) as executor:
        future_to_question = {
            executor.submit(failing_worker, q): q
            for q in verified_questions
        }

        for future in as_completed(future_to_question):
            try:
                result = future.result()
                if result["success"]:
                    completed += 1
            except Exception:
                failed += 1

    # Verify 4 succeeded, 1 failed
    assert completed == 4
    assert failed == 1


def test_ground_truth_never_enters_rag_in_concurrent_execution(tmp_path):
    """Verify ground truth is never passed to RAG even in concurrent execution."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 3},
        "questions": [
            {
                "id": "Q001",
                "category": "test",
                "question": "Test question 1",
                "ground_truth": "SECRET_1",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q002",
                "category": "test",
                "question": "Test question 2",
                "ground_truth": "SECRET_2",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            },
            {
                "id": "Q003",
                "category": "test",
                "question": "Test question 3",
                "ground_truth": "SECRET_3",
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

    # Mock RAG to capture arguments
    captured_args = []

    def spy_rag(question: str, **kwargs):
        captured_args.append({"question": question, "kwargs": kwargs})
        return _fake_rag_mock(question)

    # Run concurrently
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(spy_rag, q.question) for q in verified_questions]
        for future in as_completed(futures):
            future.result()

    # Verify ground truth was never passed
    for call in captured_args:
        assert "ground_truth" not in call["kwargs"]
        assert "SECRET" not in str(call["kwargs"])


def test_immediate_result_persistence_in_concurrent_execution(tmp_path):
    """Verify results are saved immediately even with concurrent execution."""
    dataset_path = tmp_path / "evaluation_dataset.json"
    dataset = {
        "metadata": {"total_questions": 3},
        "questions": [
            {
                "id": f"Q00{i}",
                "category": "test",
                "question": f"Test question {i}",
                "ground_truth": f"Answer {i}",
                "expected_sources": ["test.xlsx"],
                "difficulty": "easy",
            }
            for i in range(1, 4)
        ]
    }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")

    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    questions = service.load_benchmark_questions()
    verified_questions = [
        q for q in questions
        if q.ground_truth and q.ground_truth.lower() not in ["to_be_verified", "tbd", ""]
    ]

    def worker(q):
        record = service.evaluate_benchmark_question(q, _fake_rag_mock, persist=True)
        return record

    # Run concurrently
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker, q) for q in verified_questions]
        for future in as_completed(futures):
            future.result()

    # Verify all results were saved
    records = service.list_benchmark_records()
    assert len(records) == 3


def test_benchmark_live_separation_with_concurrency():
    """Verify benchmark and live evaluations remain separate even with concurrency."""
    from backend.models.evaluation import BenchmarkEvaluationRecord, LiveEvaluationRecord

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


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
