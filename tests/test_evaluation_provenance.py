import hashlib
import json
from pathlib import Path

from backend.models.evaluation import BenchmarkEvaluationRecord, BenchmarkQuestion
from backend.services.evaluation_service import (
    EvaluationService,
    capture_live_evaluation_artifacts,
)


def _fake_rag(question: str):
    return {
        "answer": f"Answer for {question}",
        "contexts": ["retrieved evidence"],
        "citations": ["source.pdf"],
        "latency_ms": 10,
    }


def test_new_benchmark_record_persists_dataset_hash_and_model_configuration(tmp_path):
    dataset_path = tmp_path / "questions.json"
    dataset_path.write_text(json.dumps({"questions": []}), encoding="utf-8")
    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    try:
        item = BenchmarkQuestion(id="Q001", category="Test", question="A question")
        record = service.evaluate_benchmark_question(item, _fake_rag)

        assert record.dataset_sha256 == hashlib.sha256(dataset_path.read_bytes()).hexdigest()
        assert record.model_configuration == service.benchmark_provenance()["model_configuration"]
        persisted = BenchmarkEvaluationRecord.model_validate_json(
            (service.benchmark_dir / f"{record.record_id}.json").read_text(encoding="utf-8")
        )
        assert persisted.dataset_sha256 == record.dataset_sha256
        assert persisted.model_configuration == record.model_configuration
    finally:
        service.shutdown()


def test_historical_benchmark_record_without_provenance_remains_readable():
    historical = BenchmarkEvaluationRecord.model_validate({
        "record_id": "bench_historical",
        "question_id": "Q001",
        "category": "Test",
        "question": "A question",
        "answer": "An answer",
        "latency_ms": 10,
        "timestamp": "2025-01-01T00:00:00Z",
    })

    assert historical.dataset_sha256 is None
    assert historical.model_configuration is None


def test_run_scoped_record_read_uses_manifest_index_without_scanning_history(tmp_path, monkeypatch):
    service = EvaluationService(results_dir=tmp_path / "results")
    try:
        record = BenchmarkEvaluationRecord(
            record_id="bench_indexed",
            benchmark_run_id="run_indexed",
            question_id="Q001",
            category="Test",
            question="A question",
            answer="An answer",
            latency_ms=10,
            timestamp="2026-01-01T00:00:00Z",
        )
        service._persist_benchmark(record)
        service.persist_run_manifest({
            "run_id": "run_indexed",
            "questions": {"Q001": {"record_id": "bench_indexed"}},
        })

        original_glob = Path.glob

        def reject_benchmark_scan(path, pattern):
            if path == service.benchmark_dir:
                raise AssertionError("run-scoped read scanned all historical records")
            return original_glob(path, pattern)

        monkeypatch.setattr(Path, "glob", reject_benchmark_scan)
        loaded = service.list_benchmark_records(run_id="run_indexed")
        assert [item.record_id for item in loaded] == ["bench_indexed"]
        metric_records = service.list_benchmark_metric_records(run_id="run_indexed")
        assert metric_records == [{
            "record_id": "bench_indexed",
            "question_id": "Q001",
            "category": "Test",
            "status": "completed",
            "metrics": [],
            "latency_ms": 10.0,
            "started_at": "2026-01-01T00:00:00Z",
            "completed_at": None,
        }]
    finally:
        service.shutdown()


def test_live_evaluation_record_persists_groq_answer_provider(tmp_path, monkeypatch):
    dataset_path = tmp_path / "questions.json"
    dataset_path.write_text(json.dumps({"questions": []}), encoding="utf-8")
    service = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    try:
        monkeypatch.setattr(
            service,
            "_finish_live_evaluation",
            lambda pending, artifact: pending,
        )
        artifact = capture_live_evaluation_artifacts(
            query="What are the possible stages of the employee exit process?",
            response={
                "answer": "Resignation, notice period, and an exit interview.",
                "retrieved_contexts": [],
                "citations": ["01_HR_Employee_Handbook_Revised.pdf"],
                "provider_used": "groq:openai/gpt-oss-120b",
            },
            response_latency_ms=25.0,
        )

        assert artifact.answer_provider == "groq:openai/gpt-oss-120b"

        record, future = service.queue_live_evaluation(artifact=artifact)
        future.result(timeout=5)

        persisted = json.loads(
            (service.live_dir / f"{record.record_id}.json").read_text(encoding="utf-8")
        )
        assert persisted["answer_provider"] == "groq:openai/gpt-oss-120b"
        assert persisted["status"] == "evaluating"
    finally:
        service.shutdown()
