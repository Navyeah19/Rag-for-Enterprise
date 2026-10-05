import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from backend.models.evaluation import BenchmarkQuestion
from backend.routers import admin_router
from backend.services.hybrid_search import HybridSearchService as _HybridSearchService
from backend.services.evaluation_metrics import score_context_recall
from backend.services.evaluation_service import EvaluationService
from backend.services import evaluation_service as evaluation_service_module
from backend.services.entity_grounding import _structured_block

_ORIGINAL_RERANKER = _HybridSearchService._reranker


def _metric(record, name):
    return next(item for item in record.metrics if item.metric_name == name)


def test_benchmark_worker_passes_dataset_ground_truth_and_persists_real_rag_artifact(tmp_path, monkeypatch):
    service = EvaluationService(
        dataset_path=tmp_path / "dataset.json",
        results_dir=tmp_path / "results",
    )
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    question = BenchmarkQuestion(
        id="Q001", category="test", question="Where does Ada work?",
        ground_truth="Ada works in Research.",
        expected_sources=["people.pdf"], ground_truth_status="verified",
    )
    captured = {}

    def actual_artifact_stub(*, question, use_semantic_cache, **kwargs):
        captured["rag_kwargs"] = kwargs
        return {
            "answer": "Ada works in Research.",
            "retrieved_contexts": [{
                "documentName": "people.pdf",
                "chunk_text": "Ada works in Research.",
                "metadata": {"page": 2, "chunk_id": "people-p2-c1"},
            }],
            "citations": ["people.pdf"],
            "latency_ms": 27.0,
            "cache_status": "bypassed" if not use_semantic_cache else "miss",
            "timings": {"embedding_time": 2.0, "generation_time": 5.0},
        }

    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(admin_router, "run_agentic_rag", actual_artifact_stub)
    try:
        result = admin_router._evaluate_single_question(question, "context-recall-test")
        assert "ground_truth" not in captured["rag_kwargs"]
        record = service.list_benchmark_records()[0]
        recall = _metric(record, "context_recall")
        assert result["success"] is True
        assert recall.status == "computed"
        assert recall.score == 1.0
        assert record.ground_truth == question.ground_truth
        assert record.expected_sources == question.expected_sources
        assert record.contexts == ["people.pdf: Ada works in Research."]
        assert record.retrieved_contexts[0]["metadata"]["page"] == 2
        assert record.source_metadata[0]["documentName"] == "people.pdf"
        assert record.cache_status == "bypassed"
        assert "metric_time" in record.timings and "persistence_time" in record.timings
    finally:
        service.shutdown()


def test_context_recall_requires_both_reference_and_retrieved_context():
    assert score_context_recall("A real reference", ["The reference is here."]).status == "computed"
    assert score_context_recall(None, ["The reference is here."]).status == "not_applicable"
    assert score_context_recall("A real reference", []).status == "not_applicable"
    assert score_context_recall("TO_BE_VERIFIED", ["some context"]).status == "not_applicable"


def test_live_context_recall_only_uses_explicit_reference(tmp_path):
    service = EvaluationService(dataset_path=tmp_path / "dataset.json", results_dir=tmp_path / "results")
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    try:
        missing = service.evaluate_live(
            query="Question", generated_answer="Answer", retrieved_contexts=["Answer"], persist=False,
        )
        explicit = service.evaluate_live(
            query="Question", generated_answer="Reference answer", retrieved_contexts=["Reference answer"],
            ground_truth="Reference answer", persist=False,
        )
        assert _metric(missing, "context_recall").status == "not_applicable"
        assert _metric(missing, "context_recall").explanation == "Context recall requires a usable ground-truth answer; missing/empty/TO_BE_VERIFIED is N/A, not zero."
        assert _metric(explicit, "context_recall").status == "computed"
        assert _metric(explicit, "context_recall").score == 1.0
    finally:
        service.shutdown()


def test_benchmark_timeout_is_recorded_and_other_questions_continue(tmp_path, monkeypatch):
    service = EvaluationService(dataset_path=tmp_path / "dataset.json", results_dir=tmp_path / "results")
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(admin_router, "settings", SimpleNamespace(
        eval_max_concurrency=2, eval_slow_generation_ms=100000, eval_question_timeout_seconds=1,
    ))
    from backend.routers.admin_router import _benchmark_lock, _benchmark_runs
    with _benchmark_lock:
        _benchmark_runs.pop("timeout-test", None)

    def evaluate(question, run_id):
        if question.id == "SLOW":
            time.sleep(1.1)
        return {"success": True, "question_id": question.id, "record_id": question.id, "timings": {"total_time": 10}}

    monkeypatch.setattr(admin_router, "_evaluate_single_question", evaluate)
    questions = [
        BenchmarkQuestion(id="SLOW", category="test", question="slow", ground_truth="gt"),
        BenchmarkQuestion(id="FAST1", category="test", question="fast1", ground_truth="gt"),
        BenchmarkQuestion(id="FAST2", category="test", question="fast2", ground_truth="gt"),
        BenchmarkQuestion(id="NA", category="test", question="not answerable", ground_truth=None),
    ]
    try:
        admin_router.run_benchmark_evaluation("timeout-test", questions)
        manifest = next(item for item in service.list_run_manifests() if item["run_id"] == "timeout-test")
        assert manifest["questions"]["SLOW"]["status"] == "timeout"
        assert manifest["questions"]["SLOW"]["error"]
        assert manifest["questions"]["FAST1"]["status"] == "completed"
        assert manifest["questions"]["FAST2"]["status"] == "completed"
        assert manifest["questions"]["NA"]["status"] == "not_answerable"
        assert manifest["performance"]["completed"] == 2
        assert manifest["performance"]["timeout"] == 1
        assert manifest["performance"]["not_answerable"] == 1
    finally:
        service.shutdown()


def test_json_checkpoint_write_retries_transient_windows_permission_error(tmp_path, monkeypatch):
    target = tmp_path / "run.json"
    real_replace = evaluation_service_module.os.replace
    attempts = 0

    def transiently_locked(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError("temporary Windows file lock")
        return real_replace(source, destination)

    monkeypatch.setattr(evaluation_service_module.os, "replace", transiently_locked)
    evaluation_service_module._atomic_write_text(target, '{"saved": true}')
    assert attempts == 2
    assert target.read_text(encoding="utf-8") == '{"saved": true}'


def test_expensive_model_and_provider_initialization_is_singleton_under_concurrency(monkeypatch):
    import backend.services.embedding_service as embedding_service
    import backend.services.hybrid_search as hybrid_search

    provider = object()
    provider_calls = 0
    monkeypatch.setattr(embedding_service, "_provider", None)
    monkeypatch.setattr(embedding_service, "settings", SimpleNamespace(embedding_provider="test-provider"))

    def make_provider():
        nonlocal provider_calls
        provider_calls += 1
        time.sleep(0.02)
        return provider

    monkeypatch.setitem(embedding_service._PROVIDERS, "test-provider", make_provider)
    with ThreadPoolExecutor(max_workers=8) as pool:
        providers = list(pool.map(lambda _: embedding_service.get_embedding_provider(), range(16)))
    assert provider_calls == 1
    assert all(item is provider for item in providers)

    cross_encoder_calls = 0
    cross_encoder = object()

    def make_cross_encoder():
        nonlocal cross_encoder_calls
        cross_encoder_calls += 1
        time.sleep(0.02)
        return cross_encoder

    monkeypatch.setattr(hybrid_search, "_RERANKER_INSTANCE", None)
    monkeypatch.setattr(hybrid_search, "_create_reranker", make_cross_encoder)
    monkeypatch.setattr(hybrid_search.HybridSearchService, "_reranker", _ORIGINAL_RERANKER)
    assert hybrid_search._RERANKER_INSTANCE is None
    assert hybrid_search.HybridSearchService._reranker.__globals__ is hybrid_search.__dict__
    with ThreadPoolExecutor(max_workers=8) as pool:
        rerankers = list(pool.map(lambda _: hybrid_search.HybridSearchService._reranker(), range(16)))
    assert cross_encoder_calls == 1
    assert all(item is cross_encoder for item in rerankers)


def test_department_cross_document_grounding_initializes_employee_maps():
    block = _structured_block(
        {"kind": "department", "hint": "AI Engineering"},
        verified_members=[],
        alloc_rows=[],
        dir_rows=[{"values": {"employeeid": "EMP001", "employeename": "Aarav Sharma", "department": "AI Engineering"}}],
        locations={},
        unsupported_depts=[],
        floor_plan_text="",
        source_names=["Employee_Directory.xlsx"],
    )
    assert "EMPLOYEES (1 records from the employee directory)" in block
    assert "EMP001: Aarav Sharma (AI Engineering)" in block


def test_failed_question_is_not_counted_as_completed(tmp_path, monkeypatch):
    service = EvaluationService(dataset_path=tmp_path / "dataset.json", results_dir=tmp_path / "results")
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(admin_router, "settings", SimpleNamespace(
        eval_max_concurrency=1, eval_slow_generation_ms=100000, eval_question_timeout_seconds=1,
    ))
    from backend.routers.admin_router import _benchmark_lock, _benchmark_runs
    with _benchmark_lock:
        _benchmark_runs.pop("failure-test", None)
    monkeypatch.setattr(admin_router, "_evaluate_single_question", lambda question, run_id: {
        "success": False, "question_id": question.id, "error": "simulated retrieval error",
    })
    try:
        admin_router.run_benchmark_evaluation("failure-test", [
            BenchmarkQuestion(id="FAIL", category="test", question="fails", ground_truth="gt"),
        ])
        manifest = next(item for item in service.list_run_manifests() if item["run_id"] == "failure-test")
        state = manifest["questions"]["FAIL"]
        assert state["status"] == "failed"
        assert state["error"] == "simulated retrieval error"
        assert manifest["performance"]["completed"] == 0
        assert manifest["performance"]["failed"] == 1
    finally:
        service.shutdown()
