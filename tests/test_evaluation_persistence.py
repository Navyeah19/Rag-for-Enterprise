"""Durability guarantees for the Evaluation Dashboard.

These tests exercise the persisted run manifests and per-question records:
summaries survive service restarts, interrupted runs are reconciled, concurrent
start requests cannot create a second run, and historical runs are preserved.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.routers import admin_router
from backend.services.evaluation_service import EvaluationService

QUESTIONS = [
    {
        "id": "Q001",
        "category": "HR",
        "question": "How many annual leave days do employees receive?",
        "ground_truth": "Employees receive twenty days of annual leave.",
        "expected_sources": ["Leave_Policy.pdf"],
        "difficulty": "easy",
        "ground_truth_status": "verified",
    },
    {
        "id": "Q002",
        "category": "HR",
        "question": "Who approves annual leave requests?",
        "ground_truth": "Managers approve annual leave requests.",
        "expected_sources": ["Leave_Policy.pdf"],
        "difficulty": "medium",
        "ground_truth_status": "human_approved",
    },
    {
        "id": "Q003",
        "category": "IT",
        "question": "What is the laptop refresh cycle?",
        "ground_truth": "Laptops are refreshed every three years.",
        "expected_sources": ["IT_Policy.pdf"],
        "difficulty": "easy",
        "ground_truth_status": "unverified",
    },
]


def _fake_rag(question: str, **_kwargs):
    return {
        "answer": f"Policy answer for: {question}",
        "retrieved_contexts": [f"Leave_Policy.pdf: Policy answer for: {question}"],
        "citations": ["Leave_Policy.pdf"],
        "latency_ms": 1000.0,
        "citation_details": [
            {"documentName": "Leave_Policy.pdf", "chunk_text": f"Policy answer for: {question}"}
        ],
    }


@pytest.fixture()
def service(tmp_path):
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(json.dumps({"questions": QUESTIONS}), encoding="utf-8")
    instance = EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "results")
    yield instance
    instance.shutdown()


@pytest.fixture(autouse=True)
def _clean_run_state():
    with admin_router._benchmark_lock:
        admin_router._benchmark_runs.clear()
    yield
    with admin_router._benchmark_lock:
        admin_router._benchmark_runs.clear()


def _seed_completed_run(service: EvaluationService, run_id: str = "run-completed") -> dict:
    questions = service.load_benchmark_questions()
    manifest = {
        "run_id": run_id,
        "status": "completed",
        "started_at": "2026-11-04T10:00:00+00:00",
        "updated_at": "2026-11-04T10:05:00+00:00",
        "completed_at": "2026-11-04T10:05:00+00:00",
        "total": len(questions),
        "skipped": 0,
        "effective_concurrency": 2,
        "dataset_name": service.dataset_path.name,
        "dataset_sha256": "fixture-sha",
        "questions": {},
    }
    for question in questions:
        record = service.evaluate_benchmark_question(
            question, _fake_rag, persist=True, benchmark_run_id=run_id
        )
        manifest["questions"][question.id] = {
            "status": "completed",
            "record_id": record.record_id,
            "started_at": record.started_at,
            "completed_at": record.completed_at,
            "timings": record.timings,
        }
    return manifest


def _manifest_for(service: EvaluationService, run_id: str) -> dict:
    return next(item for item in service.list_run_manifests() if item["run_id"] == run_id)


def test_run_summary_contains_durable_metrics_and_latency(service):
    manifest = _seed_completed_run(service)
    summary = service.build_run_summary(manifest, questions=service.load_benchmark_questions())

    assert summary["run_id"] == "run-completed"
    assert summary["status"] == "completed"
    assert summary["dataset_name"] == "dataset.json"
    assert summary["dataset_sha256"] == "fixture-sha"
    assert summary["total_questions"] == 3
    assert summary["completed"] == 3
    assert summary["failed"] == 0
    assert summary["pending"] == 0
    assert summary["record_count"] == 3
    assert summary["evaluated_records"] == 3
    assert summary["with_reference"] == 3
    assert summary["human_approved"] == 2

    metric_names = {metric["metric_name"] for metric in summary["metrics"]}
    assert metric_names == {
        "faithfulness",
        "answer_relevancy",
        "context_precision",
        "context_recall",
        "citation_correctness",
        "response_latency",
    }
    assert summary["average_response_latency_ms"] == pytest.approx(1000.0)
    assert summary["median_response_latency_ms"] == pytest.approx(1000.0)


def test_summary_and_metrics_survive_service_restart(service, monkeypatch):
    manifest = _seed_completed_run(service)
    expected_summary = service.build_run_summary(manifest, questions=service.load_benchmark_questions())
    manifest["summary"] = expected_summary
    service.persist_run_manifest(manifest)

    restarted = EvaluationService(
        dataset_path=service.dataset_path, results_dir=service.results_dir
    )
    monkeypatch.setattr(admin_router, "evaluation_service", restarted)
    try:
        summary = admin_router.evaluation_summary()
        metrics = admin_router.evaluation_metrics()

        assert summary["latest_run"]["run_id"] == "run-completed"
        assert summary["latest_run"]["status"] == "completed"
        assert summary["latest_completed_run"]["run_id"] == "run-completed"
        assert summary["completed"] == 3
        assert metrics["selected_run_id"] == "run-completed"

        persisted = {
            metric["metric_name"]: metric for metric in expected_summary["metrics"]
        }
        returned = {metric["metric_name"]: metric for metric in metrics["benchmark"]["metrics"]}
        for name, metric in persisted.items():
            assert returned[name]["computed_count"] == metric["computed_count"]
            if metric["average_score"] is None:
                assert returned[name]["average_score"] is None
            else:
                assert returned[name]["average_score"] == pytest.approx(metric["average_score"])
    finally:
        restarted.shutdown()


def test_running_manifest_is_marked_interrupted_after_restart(service, monkeypatch):
    service.persist_run_manifest({
        "run_id": "run-interrupted",
        "status": "running",
        "started_at": "2026-11-04T11:00:00+00:00",
        "updated_at": "2026-11-04T11:02:00+00:00",
        "completed_at": None,
        "total": 3,
        "skipped": 0,
        "questions": {
            "Q001": {"status": "completed", "record_id": "existing"},
            "Q002": {"status": "running", "attempts": 1},
            "Q003": {"status": "pending", "attempts": 0},
        },
    })
    monkeypatch.setattr(admin_router, "evaluation_service", service)

    status = admin_router.get_benchmark_status("run-interrupted")
    assert status["status"] == "interrupted"
    assert "interrupted" in status["error"].lower()
    assert status["summary"]["status"] == "interrupted"
    assert status["completed"] == 1
    assert status["running"] == 1
    assert status["summary"]["pending"] == 1

    on_disk = _manifest_for(service, "run-interrupted")
    assert on_disk["status"] == "interrupted"
    assert on_disk["summary"]["status"] == "interrupted"

    latest = admin_router.get_latest_benchmark_run()
    assert latest["run"]["run_id"] == "run-interrupted"
    assert latest["run"]["status"] == "interrupted"


def test_concurrent_start_requests_create_one_run(service, monkeypatch):
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(admin_router, "run_benchmark_evaluation", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_router, "settings", SimpleNamespace(eval_max_concurrency=2))

    barrier = threading.Barrier(2)

    def _start():
        barrier.wait(timeout=5)
        return admin_router.start_benchmark()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_start) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]

    started = [result for result in results if not result.get("error")]
    rejected = [result for result in results if result.get("error")]
    assert len(started) == 1
    assert len(rejected) == 1
    assert "already running" in rejected[0]["error"].lower()

    manifests = [item for item in service.list_run_manifests() if item.get("status") == "running"]
    assert len(manifests) == 1
    assert manifests[0]["run_id"] == started[0]["run_id"]

    third = admin_router.start_benchmark()
    assert "already running" in third["error"].lower()
    assert len([item for item in service.list_run_manifests() if item.get("status") == "running"]) == 1


def test_completed_runner_persists_summary_and_keeps_history(service, monkeypatch):
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(
        admin_router,
        "settings",
        SimpleNamespace(eval_max_concurrency=2, eval_slow_generation_ms=100000),
    )

    historical = {
        "run_id": "run-historical",
        "status": "completed",
        "started_at": "2026-11-03T09:00:00+00:00",
        "updated_at": "2026-11-03T09:10:00+00:00",
        "completed_at": "2026-11-03T09:10:00+00:00",
        "total": 1,
        "skipped": 0,
        "summary": {"run_id": "run-historical", "metrics": [], "completed": 1},
        "questions": {"Q001": {"status": "completed", "record_id": "old-record"}},
    }
    service.persist_run_manifest(historical)

    questions = service.load_benchmark_questions()
    service.persist_run_manifest({
        "run_id": "run-durable",
        "status": "running",
        "started_at": "2026-11-04T12:00:00+00:00",
        "completed_at": None,
        "total": len(questions),
        "skipped": 0,
        "questions": {
            question.id: {"status": "pending", "attempts": 0} for question in questions
        },
    })

    def _fake_evaluate(question, run_id):
        record = service.evaluate_benchmark_question(
            question, _fake_rag, persist=True, benchmark_run_id=run_id
        )
        return {"success": True, "record_id": record.record_id, "timings": record.timings}

    monkeypatch.setattr(admin_router, "_evaluate_single_question", _fake_evaluate)
    admin_router.run_benchmark_evaluation("run-durable", questions)

    manifest = _manifest_for(service, "run-durable")
    assert manifest["status"] == "completed"
    assert manifest["summary"]["completed"] == 3
    assert manifest["summary"]["median_response_latency_ms"] == pytest.approx(1000.0)
    assert manifest["summary"]["metrics"]

    on_disk = json.loads(
        (service.runs_dir / "run-durable.json").read_text(encoding="utf-8")
    )
    assert on_disk["summary"]["run_id"] == "run-durable"
    assert on_disk["summary"]["metrics"] == manifest["summary"]["metrics"]

    preserved = _manifest_for(service, "run-historical")
    assert preserved["status"] == "completed"
    assert preserved["summary"]["run_id"] == "run-historical"
    assert "summary" in preserved
    assert preserved["summary"]["completed"] == 1


def test_latest_endpoint_empty_state(service, monkeypatch):
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    assert admin_router.get_latest_benchmark_run() == {"run": None}
    assert admin_router.list_benchmark_runs() == {
        "runs": [], "total": 0, "offset": 0, "limit": None,
    }


def test_manifest_reads_are_cached_and_invalidate_on_change(service):
    manifest = _seed_completed_run(service)
    service.persist_run_manifest(manifest)

    first = _manifest_for(service, "run-completed")
    assert first["status"] == "completed"

    # Cached manifests are copied before being handed out, so a caller that
    # edits the top-level status cannot poison later dashboard reads.
    first["status"] = "tampered"
    assert _manifest_for(service, "run-completed")["status"] == "completed"

    service.persist_run_manifest({
        **manifest,
        "status": "completed_with_failures",
        "updated_at": "2026-11-04T10:06:00+00:00",
    })
    assert _manifest_for(service, "run-completed")["status"] == "completed_with_failures"


def test_metric_record_cache_returns_copies_and_tracks_manifest(service):
    manifest = _seed_completed_run(service)
    service.persist_run_manifest(manifest)

    records = service.list_benchmark_metric_records(run_id="run-completed")
    assert len(records) == 3
    records[0]["status"] = "failed"

    again = service.list_benchmark_metric_records(run_id="run-completed")
    assert {record["status"] for record in again} == {"completed"}

    # Rewriting the manifest invalidates the aggregate so removed records are
    # no longer served from the previous read.
    service.persist_run_manifest({**manifest, "updated_at": "2026-11-04T10:07:00+00:00"})
    (service.benchmark_dir / f"{manifest['questions']['Q001']['record_id']}.json").unlink()
    assert len(service.list_benchmark_metric_records(run_id="run-completed")) == 2


def test_live_record_cache_tracks_new_records(service):
    first = service.evaluate_live(
        query="first live question",
        generated_answer="first answer",
        retrieved_contexts=["first context"],
        citations=["Leave_Policy.pdf"],
        latency_ms=10.0,
    )
    assert [record.record_id for record in service.list_live_records()] == [first.record_id]

    second = service.evaluate_live(
        query="second live question",
        generated_answer="second answer",
        retrieved_contexts=["second context"],
        citations=["IT_Policy.pdf"],
        latency_ms=20.0,
    )
    cached_ids = {record.record_id for record in service.list_live_records()}
    assert cached_ids == {first.record_id, second.record_id}


def test_live_results_endpoint_omits_heavy_fields_until_detail_requested(service, monkeypatch):
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    record = service.evaluate_live(
        query="What is the leave policy?",
        generated_answer="Employees receive 20 days.",
        retrieved_contexts=["Leave policy context: 20 days."],
        citations=["Leave_Policy.pdf"],
        latency_ms=321.0,
    )

    listing = admin_router.evaluation_live_results(limit=50, include_details=False)
    assert listing["live_total"] == 1
    item = listing["live_results"][0]
    assert item["record_id"] == record.record_id
    assert item["query"] == "What is the leave policy?"
    for field in (
        "contexts", "retrieved_contexts", "retrieval_context_text",
        "source_metadata", "metric_results", "timings",
    ):
        assert field not in item

    detail = admin_router.evaluation_live_result(record.record_id)
    assert detail["contexts"] == ["Leave policy context: 20 days."]
    assert detail["metrics"]

    with_details = admin_router.evaluation_live_results(limit=50, include_details=True)
    assert with_details["live_results"][0]["contexts"] == ["Leave policy context: 20 days."]

    with pytest.raises(HTTPException) as excinfo:
        admin_router.evaluation_live_result("live_missing")
    assert excinfo.value.status_code == 404


def test_benchmark_runs_endpoint_paginates_newest_first(service, monkeypatch):
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    for index, status in enumerate(("completed", "failed", "interrupted")):
        service.persist_run_manifest({
            "run_id": f"run-{index}",
            "status": status,
            "started_at": f"2026-11-0{index + 1}T09:00:00+00:00",
            "updated_at": f"2026-11-0{index + 1}T09:10:00+00:00",
            "completed_at": f"2026-11-0{index + 1}T09:10:00+00:00",
            "total": 3,
            "skipped": 0,
            "questions": {"Q001": {"status": "completed"}},
        })

    page = admin_router.list_benchmark_runs(limit=2, offset=0)
    assert page["total"] == 3
    assert (page["limit"], page["offset"]) == (2, 0)
    assert [run["run_id"] for run in page["runs"]] == ["run-2", "run-1"]

    next_page = admin_router.list_benchmark_runs(limit=2, offset=2)
    assert [run["run_id"] for run in next_page["runs"]] == ["run-0"]

    unpaginated = admin_router.list_benchmark_runs()
    assert unpaginated["total"] == 3
    assert [run["run_id"] for run in unpaginated["runs"]] == ["run-2", "run-1", "run-0"]


def test_status_progress_poll_omits_summary_and_reports_queued(service, monkeypatch):
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    service.persist_run_manifest({
        "run_id": "run-progress",
        "status": "running",
        "started_at": "2026-11-04T12:00:00+00:00",
        "updated_at": "2026-11-04T12:00:05+00:00",
        "completed_at": None,
        "total": 4,
        "skipped": 0,
        "questions": {
            "Q001": {"status": "completed"},
            "Q002": {"status": "running"},
            "Q003": {"status": "pending"},
            "Q004": {"status": "pending"},
        },
    })
    with admin_router._benchmark_lock:
        admin_router._benchmark_runs["run-progress"] = {
            "run_id": "run-progress",
            "status": "running",
        }

    light = admin_router.get_benchmark_status("run-progress", include_summary=False)
    assert "summary" not in light
    assert light["status"] == "running"
    assert (
        light["completed"], light["queued"], light["pending"],
        light["running"], light["failed"], light["total"],
    ) == (1, 2, 2, 1, 0, 4)

    full = admin_router.get_benchmark_status("run-progress", include_summary=True)
    assert full["summary"]["run_id"] == "run-progress"
