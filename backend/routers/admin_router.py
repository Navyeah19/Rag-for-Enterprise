"""Administrative API: audit trail, agent decision log, email log, and system
statistics. Every endpoint requires the ``admin`` role.
"""

from __future__ import annotations

import threading
import time
import uuid
import logging
import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from backend.services.security_service import require_roles
from backend.services.storage_service import storage
from backend.services.evaluation_service import (
    evaluation_service, extract_rag_artifacts, build_metric_results,
    has_usable_ground_truth, _new_record_id, _utc_timestamp,
)
from backend.services.evaluation_timing import collect_stage_timings
from backend.services.evaluation_metrics import aggregate_metric_results
from backend.services.agent_service import run_agentic_rag
from backend.config import settings

router = APIRouter(prefix="/admin", tags=["Admin"])
logger = logging.getLogger(__name__)

_admin = require_roles("admin")

# Benchmark run state tracking
_benchmark_runs = {}
_benchmark_lock = threading.Lock()


def _latest_run_manifest(run_id: str | None = None, prefer_completed: bool = True):
    manifests = evaluation_service.list_run_manifests()
    if run_id:
        for m in manifests:
            if m.get("run_id") == run_id:
                return m
    dataset_ids = {question.id for question in evaluation_service.load_benchmark_questions()}
    current_dataset_manifests = [
        manifest for manifest in manifests
        if set((manifest.get("questions") or {}).keys()) == dataset_ids
    ]
    current_dataset_manifests.sort(
        key=lambda manifest: manifest.get("updated_at") or manifest.get("started_at") or "",
        reverse=True,
    )
    if not current_dataset_manifests:
        return None
    if prefer_completed:
        completed = [
            manifest for manifest in current_dataset_manifests
            if manifest.get("status") in {"completed", "completed_with_failures"}
        ]
        if completed:
            return completed[0]
    return current_dataset_manifests[0]


def _latest_run_records(run_id: str | None = None):
    manifest = _latest_run_manifest(run_id=run_id, prefer_completed=True)
    if manifest:
        return evaluation_service.list_benchmark_records(run_id=manifest.get("run_id"), deduplicate=True)
    return []


class BenchmarkQuestionRunRequest(BaseModel):
    question: str


@router.get("/evaluation/questions")
def evaluation_questions(
    category: str | None = None,
    search: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    response: Response = None,
    _: dict = Depends(_admin),
):
    """List the canonical PDF questions with server-side search and paging."""
    if response is not None:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    questions = evaluation_service.load_benchmark_questions()
    category_counts: dict[str, int] = {}
    for item in questions:
        category_counts[item.category] = category_counts.get(item.category, 0) + 1
    filtered = questions
    if category:
        filtered = [item for item in filtered if item.category.casefold() == category.casefold()]
    if search:
        needle = search.casefold().strip()
        filtered = [
            item for item in filtered
            if needle in item.id.casefold() or needle in item.question.casefold()
        ]
    total = len(filtered)
    start = (page - 1) * page_size
    return {
        "questions": [item.model_dump() for item in filtered[start:start + page_size]],
        "categories": [
            {"name": name, "count": count}
            for name, count in category_counts.items()
        ],
        "dataset_total": len(questions),
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }


@router.get("/evaluation/questions/{question_id}")
def evaluation_question(question_id: str, response: Response = None, _: dict = Depends(_admin)):
    """Fetch one PDF question by its stable Q001-Q300 identifier."""
    if response is not None:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    item = next(
        (question for question in evaluation_service.load_benchmark_questions()
         if question.id.casefold() == question_id.casefold()),
        None,
    )
    if item is None:
        raise HTTPException(status_code=404, detail=f"Unknown evaluation question ID: {question_id}")
    return item.model_dump()


@router.post("/evaluation/questions/{question_id}/run")
def run_sample_benchmark_question(
    question_id: str,
    request: BenchmarkQuestionRunRequest,
    _: dict = Depends(_admin),
):
    """Run one selected question, verifying its submitted text against the PDF."""
    question = next(
        (item for item in evaluation_service.load_benchmark_questions()
         if item.id.casefold() == question_id.casefold()),
        None,
    )
    if question is None:
        raise HTTPException(status_code=404, detail=f"Unknown evaluation question ID: {question_id}")
    if request.question != question.question:
        raise HTTPException(status_code=422, detail="Submitted question text does not match the selected PDF question.")

    run_id = f"sample_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    state = {
        "status": "running", "started_at": now, "completed_at": None,
        "error": None, "attempts": 1,
    }
    manifest = {
        "run_id": run_id, "status": "running", "started_at": now,
        "updated_at": now, "completed_at": None, "total": 1,
        "skipped": 0, "effective_concurrency": 1,
        "questions": {question.id: state},
        "sample_question_id": question.id,
    }
    evaluation_service.persist_run_manifest(manifest)
    result = _evaluate_single_question(question, run_id)
    state.update({
        "status": "completed" if result.get("success") else "failed",
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "error": result.get("error"),
        "record_id": result.get("record_id"),
    })
    manifest.update({
        "status": "completed" if result.get("success") else "completed_with_failures",
        "updated_at": state["completed_at"],
        "completed_at": state["completed_at"],
    })
    evaluation_service.persist_run_manifest(manifest)
    record = next(
        (item for item in evaluation_service.list_benchmark_records(run_id=run_id, deduplicate=True)),
        None,
    )
    return {
        **result,
        "run_id": run_id,
        "question_id": question.id,
        "question": question.question,
        "status": state["status"],
        "answer": record.answer if record else None,
        "citations": record.citations if record else [],
        "metrics": [metric.model_dump() for metric in record.metrics] if record else [],
    }


def _run_progress_fields(manifest: dict) -> dict:
    states = list((manifest.get("questions") or {}).values())
    counts = {name: sum(1 for state in states if state.get("status") == name) for name in (
        "completed", "failed", "timeout", "not_answerable", "running", "pending"
    )}
    total = int(manifest.get("total", len(states)))
    progress = counts["completed"] + counts["failed"] + counts["timeout"] + counts["not_answerable"]
    started = manifest.get("started_at")
    try:
        elapsed = max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(started.replace("Z", "+00:00"))).total_seconds())
    except (AttributeError, TypeError, ValueError):
        elapsed = None
    samples = [
        float(state.get("timings", {}).get("total_time"))
        for state in states
        if state.get("status") == "completed" and state.get("timings", {}).get("total_time") is not None
    ]
    remaining = max(0, total - progress)
    eta = (sum(samples) / len(samples) * remaining / 1000.0) if samples and remaining else (0.0 if remaining == 0 else None)
    return {
        "progress": progress,
        "total": total,
        "completed": counts["completed"],
        "evaluated": counts["completed"],
        "failed": counts["failed"],
        "timeout": counts["timeout"],
        "not_answerable": counts["not_answerable"],
        "running": counts["running"],
        "remaining": remaining,
        "elapsed_seconds": round(elapsed, 1) if elapsed is not None else None,
        "estimated_remaining_seconds": round(eta, 1) if eta is not None else None,
    }


def _process_resource_snapshot() -> dict:
    try:
        import psutil
        process = psutil.Process(os.getpid())
        return {"thread_count": process.num_threads(), "rss_bytes": process.memory_info().rss}
    except Exception:
        return {"thread_count": threading.active_count(), "rss_bytes": None}


class BenchmarkRunStatus(BaseModel):
    run_id: str
    status: str  # "not_started", "running", "completed", "failed"
    progress: int
    total: int
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    evaluated: int = 0
    skipped: int = 0
    failed: int = 0


@router.get("/stats")
def system_stats(_: dict = Depends(_admin)):
    return {
        "users": len(storage.list_users()),
        "conversations": storage.count_conversations(),
        "messages": sum(len(storage.get_messages(c["id"])) for c in storage.list_conversations(limit=10000)),
        "kb_documents": len(storage.list_kb_documents()),
        "memory_entries": len(storage.list_memory_entries()),
        "email_log_entries": len(storage.list_email_log(limit=10000)),
        "agent_events": len(storage.list_agent_events(limit=10000)),
        "audit_events": len(storage.list_audit_events(limit=10000)),
        "connectors": len(storage.list_connectors()),
        "workspaces": len(storage.list_workspaces()),
    }


@router.get("/audit")
def audit_log(
    user_id: str | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    _: dict = Depends(_admin),
):
    return storage.list_audit_events(
        user_id=user_id, action=action, resource_type=resource_type, limit=limit
    )


@router.get("/agent-events")
def agent_events(
    conversation_id: str | None = None,
    risk_level: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    _: dict = Depends(_admin),
):
    return storage.list_agent_events(
        conversation_id=conversation_id, risk_level=risk_level, limit=limit
    )


@router.get("/email-log")
def email_log(
    user_id: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    _: dict = Depends(_admin),
):
    return storage.list_email_log(user_id=user_id, limit=limit)


@router.delete("/sessions/expired")
def purge_expired_sessions(_: dict = Depends(_admin)):
    return {"deleted": storage.delete_expired_sessions()}


@router.get("/evaluation/summary")
def evaluation_summary(run_id: str | None = None, _: dict = Depends(_admin)):
    """Get evaluation dataset summary and results overview."""
    try:
        # Load benchmark questions
        questions = evaluation_service.load_benchmark_questions()

        total = len(questions)
        with_reference = sum(1 for q in questions if has_usable_ground_truth(q.ground_truth))
        human_approved = sum(
            1 for q in questions
            if (q.ground_truth_status or "").casefold() in {"verified", "human_approved"}
        )
        not_answerable = sum(
            1 for q in questions
            if (q.ground_truth_status or "").casefold() in {"not_answerable", "not_answerable_from_kb", "unanswerable"}
        )
        without_ground_truth = total - with_reference
        latest_manifest = _latest_run_manifest(run_id=run_id, prefer_completed=True)
        selected_run_id = latest_manifest.get("run_id") if latest_manifest else None
        current_records = evaluation_service.list_benchmark_metric_records(
            run_id=selected_run_id, deduplicate=True
        ) if selected_run_id else []

        completed_records = [r for r in current_records if r.get("status") == "completed"]
        failed_records = [r for r in current_records if r.get("status") == "failed"]
        evaluated = len(completed_records)
        failed = len(failed_records)
        pending = max(0, total - evaluated - failed)

        # Category breakdown
        categories = {}
        for q in questions:
            cat = q.category
            if cat not in categories:
                categories[cat] = {"total": 0, "with_reference": 0, "human_approved": 0, "not_answerable": 0, "without_ground_truth": 0, "evaluated": 0, "failed": 0}
            categories[cat]["total"] += 1
            if has_usable_ground_truth(q.ground_truth):
                categories[cat]["with_reference"] += 1
            else:
                categories[cat]["without_ground_truth"] += 1
            if (q.ground_truth_status or "").casefold() in {"verified", "human_approved"}:
                categories[cat]["human_approved"] += 1
            if (q.ground_truth_status or "").casefold() in {"not_answerable", "not_answerable_from_kb", "unanswerable"}:
                categories[cat]["not_answerable"] += 1

        # Count evaluated per category
        for record in current_records:
            cat = record.get("category")
            if cat in categories:
                if record.get("status") == "completed":
                    categories[cat]["evaluated"] += 1
                elif record.get("status") == "failed":
                    categories[cat]["failed"] += 1

        # Get latest benchmark run info
        latest_run = None
        if latest_manifest:
            with _benchmark_lock:
                memory_status = _benchmark_runs.get(latest_manifest.get("run_id"))
                latest_run = dict(memory_status) if memory_status else None
            if latest_run is not None:
                latest_run.update(_run_progress_fields(latest_manifest))
            else:
                latest_run = {
                    "run_id": latest_manifest.get("run_id"),
                    "status": latest_manifest.get("status"),
                    **_run_progress_fields(latest_manifest),
                    "skipped": latest_manifest.get("skipped", 0),
                    "effective_concurrency": latest_manifest.get("effective_concurrency"),
                    "performance": latest_manifest.get("performance"),
                }

        return {
            "total_questions": total,
            "with_reference": with_reference,
            "human_approved": human_approved,
            "not_answerable": not_answerable,
            "completed": evaluated,
            "failed": failed,
            "evaluated": evaluated,
            "pending": pending,
            "categories": categories,
            "latest_run": latest_run,
            "without_ground_truth": without_ground_truth,
        }
    except Exception as e:
        return {"error": str(e), "total_questions": 0, "with_reference": 0, "human_approved": 0, "not_answerable": 0, "without_ground_truth": 0, "evaluated": 0, "completed": 0, "failed": 0, "pending": 0, "categories": {}, "latest_run": None}


@router.get("/evaluation/metrics")
def evaluation_metrics(run_id: str | None = None, _: dict = Depends(_admin)):
    """Get aggregated evaluation metrics including category breakdown."""
    try:
        manifests = evaluation_service.list_run_manifests()
        dataset_ids = {question.id for question in evaluation_service.load_benchmark_questions()}
        latest_manifest = _latest_run_manifest(run_id=run_id, prefer_completed=True)
        selected_run_id = latest_manifest.get("run_id") if latest_manifest else None
        benchmark_records = evaluation_service.list_benchmark_metric_records(run_id=selected_run_id, deduplicate=True) if selected_run_id else []
        benchmark_agg = aggregate_metric_results(benchmark_records)
        live_agg = evaluation_service.aggregate_live()

        # Compare only completed runs with the exact current PDF question ID
        # set. Historical 290-question runs and partial runs must not influence
        # the dashboard trend.
        valid_history = [
            manifest for manifest in manifests
            if manifest.get("status") in {"completed", "completed_with_failures"}
            and set((manifest.get("questions") or {}).keys()) == dataset_ids
        ][:5]
        benchmark_history = []
        for manifest in valid_history:
            history_run_id = manifest.get("run_id")
            history_records = benchmark_records if history_run_id == selected_run_id else evaluation_service.list_benchmark_metric_records(
                run_id=history_run_id, deduplicate=True
            )
            benchmark_history.append({
                "run_id": history_run_id,
                "status": manifest.get("status"),
                "started_at": manifest.get("started_at"),
                "completed_at": manifest.get("completed_at"),
                "metrics": aggregate_metric_results(history_records)["metrics"],
            })

        # Calculate category-level metrics for benchmark
        category_metrics = {}

        for record in benchmark_records:
            cat = record.get("category") or "Uncategorized"
            if cat not in category_metrics:
                category_metrics[cat] = {
                    "total": 0,
                    "evaluated": 0,
                    "metrics": {
                        "faithfulness": {"scores": [], "count": 0, "not_applicable": 0},
                        "answer_relevancy": {"scores": [], "count": 0, "not_applicable": 0},
                        "context_precision": {"scores": [], "count": 0, "not_applicable": 0},
                        "context_recall": {"scores": [], "count": 0, "not_applicable": 0},
                        "citation_correctness": {"scores": [], "count": 0, "not_applicable": 0},
                        "response_latency": {"scores": [], "count": 0, "not_applicable": 0},
                    }
                }

            category_metrics[cat]["total"] += 1
            if record.get("status") == "completed":
                category_metrics[cat]["evaluated"] += 1

            # Aggregate metrics by category
            for metric in record.get("metrics") or []:
                metric_name = metric.get("metric_name") or metric.get("name")
                if metric_name in category_metrics[cat]["metrics"]:
                    score = metric.get("score", metric.get("value"))
                    if metric.get("status") == "computed" and score is not None:
                        category_metrics[cat]["metrics"][metric_name]["scores"].append(float(score))
                        category_metrics[cat]["metrics"][metric_name]["count"] += 1
                    elif metric.get("status") == "not_applicable":
                        category_metrics[cat]["metrics"][metric_name]["not_applicable"] += 1

        # Calculate averages per category
        for cat, data in category_metrics.items():
            for metric_name, metric_data in data["metrics"].items():
                scores = metric_data["scores"]
                avg = sum(scores) / len(scores) if scores else None
                metric_data["average"] = avg
                metric_data["count"] = metric_data["count"]
                metric_data["not_applicable"] = metric_data.get("not_applicable", 0)

        return {
            "benchmark": benchmark_agg,
            "benchmark_history": benchmark_history,
            "live": live_agg,
            "category_metrics": category_metrics,
            "selected_run_id": selected_run_id,
        }
    except Exception as e:
        return {"error": str(e), "benchmark": None, "live": None, "category_metrics": {}}


@router.get("/evaluation/results")
def evaluation_results(
    run_id: str | None = None,
    limit: int = Query(500, ge=1, le=1000),
    category: str | None = None,
    difficulty: str | None = None,
    status: str | None = None,
    search: str | None = None,
    _: dict = Depends(_admin),
):
    """Get evaluation results."""
    try:
        latest_manifest = _latest_run_manifest(run_id=run_id, prefer_completed=True)
        selected_run_id = latest_manifest.get("run_id") if latest_manifest else None
        benchmark_records = _latest_run_records(run_id=selected_run_id)
        live_records = evaluation_service.list_live_records()
        
        # Map all benchmark questions
        all_questions = evaluation_service.load_benchmark_questions()
        records_by_qid = {r.question_id: r for r in benchmark_records}

        enriched_benchmark = []
        for q in all_questions:
            rec = records_by_qid.get(q.id)
            eval_status = rec.status if rec else "pending"
            item = {
                "question_id": q.id,
                "id": q.id,
                "category": q.category,
                "difficulty": q.difficulty,
                "question": q.question,
                "ground_truth": q.ground_truth,
                "expected_sources": q.expected_sources,
                "ground_truth_status": q.ground_truth_status,
                "status": eval_status,
                "evaluated": rec is not None and rec.status == "completed",
                "answer": rec.answer if rec else None,
                "generated_answer": rec.answer if rec else None,
                "contexts": rec.contexts if rec else [],
                "retrieved_contexts": rec.retrieved_contexts if rec else [],
                "citations": rec.citations if rec else [],
                "retrieved_sources": rec.citations if rec else [],
                "source_metadata": rec.source_metadata if rec else [],
                "latency_ms": rec.latency_ms if rec else None,
                "metrics": [m.model_dump() for m in rec.metrics] if rec else [],
                "cache_status": rec.cache_status if rec else "unknown",
                "record_id": rec.record_id if rec else None,
                "timings": rec.timings if rec else {},
            }
            if category and item["category"].lower() != category.lower():
                continue
            if difficulty and item["difficulty"].lower() != difficulty.lower():
                continue
            if status:
                if status == "completed" and item["status"] != "completed":
                    continue
                if status == "failed" and item["status"] != "failed":
                    continue
                if status == "pending" and item["status"] not in {"pending", "running"}:
                    continue
            if search:
                s = search.lower()
                if (
                    s not in item["question_id"].lower()
                    and s not in item["question"].lower()
                    and s not in (item["ground_truth"] or "").lower()
                    and s not in (item["answer"] or "").lower()
                ):
                    continue
            enriched_benchmark.append(item)

        newest = live_records[0] if live_records else None
        logger.info(
            "LIVE_EVAL_STATUS_REQUEST",
            extra={
                "live_record_count": len(live_records),
                "latest_job_id": newest.record_id if newest else None,
                "latest_status": newest.status if newest else None,
                "limit": limit,
            },
        )

        return {
            "benchmark_results": enriched_benchmark[:limit],
            "benchmark_total": len(enriched_benchmark),
            "benchmark_raw_total": len(all_questions),
            "live_results": [r.model_dump() for r in live_records[:limit]],
            "live_total": len(live_records),
            "selected_run_id": selected_run_id,
        }
    except Exception as e:
        logger.exception("LIVE_EVAL_STATUS_REQUEST_FAILED")
        raise


@router.get("/evaluation/benchmark/result/{record_id}")
def get_benchmark_result(record_id: str, _: dict = Depends(_admin)):
    """Get detailed benchmark result for inspection."""
    try:
        benchmark_records = evaluation_service.list_benchmark_records(deduplicate=False)
        for record in benchmark_records:
            if record.record_id == record_id:
                return record.model_dump()
        return {"error": "Result not found"}
    except Exception as e:
        return {"error": str(e)}


@router.get("/evaluation/benchmark/run/{run_id}/records")
def get_benchmark_run_records(run_id: str, _: dict = Depends(_admin)):
    """Get all benchmark records for a specific run in a single request."""
    try:
        records = evaluation_service.list_benchmark_records(run_id=run_id, deduplicate=True)
        return {
            "run_id": run_id,
            "total": len(records),
            "records": [r.model_dump() for r in records],
        }
    except Exception as e:
        return {"error": str(e), "run_id": run_id, "records": [], "total": 0}


@router.post("/evaluation/benchmark/start")
def start_benchmark(resume: bool = True, _: dict = Depends(_admin)):
    """Start a benchmark evaluation run in the background."""
    try:
        with _benchmark_lock:
            for run_id, run_data in _benchmark_runs.items():
                if run_data["status"] == "running":
                    return {"error": "A benchmark is already running", "run_id": run_id}
        all_questions = evaluation_service.load_benchmark_questions()
        manifests = evaluation_service.list_run_manifests()
        dataset_ids = {q.id for q in all_questions}
        manifest = next((m for m in manifests if m.get("status") in {"interrupted", "completed_with_failures", "running"}
                         and set(m.get("questions", {})) == dataset_ids
                         and any(q.get("status") != "completed" for q in m.get("questions", {}).values())), None) if resume else None
        resumed = manifest is not None
        if manifest is None:
            run_id = f"benchmark_{uuid.uuid4().hex[:12]}"
            manifest = {
                "run_id": run_id,
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "completed_at": None,
                "total": len(all_questions),
                "skipped": 0,
                "effective_concurrency": max(1, settings.eval_max_concurrency),
                "questions": {
                    q.id: {
                        "status": "pending",
                        "started_at": None, "completed_at": None,
                        "error": None, "attempts": 0,
                    }
                    for q in all_questions
                },
            }
        run_id = manifest["run_id"]
        manifest.update({"status": "running", "error": None, "skipped": 0, "updated_at": datetime.now(timezone.utc).isoformat()})
        evaluation_service.persist_run_manifest(manifest)
        evaluated = sum(1 for q in manifest["questions"].values() if q.get("status") == "completed")
        failed = sum(1 for q in manifest["questions"].values() if q.get("status") == "failed")
        run_status = {
            "run_id": run_id, "status": "running",
            **_run_progress_fields(manifest), "started_at": manifest["started_at"],
            "completed_at": None, "error": None, "evaluated": evaluated,
            "skipped": 0, "not_answerable": 0, "failed": failed,
            "timeout": sum(1 for state in manifest["questions"].values() if state.get("status") == "timeout"),
            "completed": evaluated,
            "effective_concurrency": manifest.get("effective_concurrency", settings.eval_max_concurrency),
            "current_question": None,
        }
        with _benchmark_lock:
            _benchmark_runs[run_id] = run_status
        benchmark_thread = threading.Thread(
            target=run_benchmark_evaluation,
            args=(run_id, all_questions),
            daemon=True,
            name=f"benchmark-worker-{run_id}",
        )
        benchmark_thread.start()

        return {
            "run_id": run_id,
            "status": "resumed" if resumed else "started",
            "total_questions": len(all_questions),
            "verified_questions": sum(1 for q in all_questions if has_usable_ground_truth(q.ground_truth)),
            "skipped_questions": 0,
            "effective_concurrency": settings.eval_max_concurrency,
            "resumed": resumed,
        }
    except Exception as e:
        return {"error": str(e), "run_id": None}


def _reconcile_manifest_status(manifest: dict) -> dict:
    with _benchmark_lock:
        is_active = manifest.get("run_id") in _benchmark_runs
    if manifest.get("status") == "running" and not is_active:
        manifest["status"] = "interrupted"
        manifest["error"] = manifest.get("error") or "Benchmark run was interrupted by process termination or server restart"
        if not manifest.get("completed_at"):
            manifest["completed_at"] = manifest.get("updated_at") or _utc_timestamp()
        try:
            evaluation_service.persist_run_manifest(manifest)
        except Exception as exc:
            logger.warning("failed_to_persist_reconciled_manifest", extra={"error": str(exc), "run_id": manifest.get("run_id")})
    return manifest


@router.get("/evaluation/benchmark/status/{run_id}")
def get_benchmark_status(run_id: str, _: dict = Depends(_admin)):
    """Get the status of a benchmark run."""
    with _benchmark_lock:
        status = _benchmark_runs.get(run_id)
    if status is not None:
        manifest = next((item for item in evaluation_service.list_run_manifests() if item.get("run_id") == run_id), None)
        return {**status, **(_run_progress_fields(manifest) if manifest else {})}
    manifest = next((item for item in evaluation_service.list_run_manifests() if item.get("run_id") == run_id), None)
    if manifest is None:
        return {"error": "Run not found", "run_id": run_id}
    manifest = _reconcile_manifest_status(manifest)
    states = list(manifest.get("questions", {}).values())
    return {**manifest, **_run_progress_fields(manifest)}


@router.get("/evaluation/benchmark/runs/{run_id}")
def get_benchmark_run(run_id: str, _: dict = Depends(_admin)):
    """Fetch status and progress for a single benchmark run."""
    with _benchmark_lock:
        if run_id in _benchmark_runs:
            return dict(_benchmark_runs[run_id])
    manifest = next((item for item in evaluation_service.list_run_manifests() if item.get("run_id") == run_id), None)
    if manifest is None:
        return {"error": "Run not found", "run_id": run_id}
    manifest = _reconcile_manifest_status(manifest)
    states = list(manifest.get("questions", {}).values())
    return {**manifest, **_run_progress_fields(manifest)}


@router.get("/evaluation/benchmark/runs")
def list_benchmark_runs(_: dict = Depends(_admin)):
    """List all benchmark runs."""
    with _benchmark_lock:
        in_memory = dict(_benchmark_runs)
    persisted = {item["run_id"]: _reconcile_manifest_status(item) for item in evaluation_service.list_run_manifests()}
    persisted.update(in_memory)
    summaries = []
    for item in sorted(persisted.values(), key=lambda value: value.get("updated_at") or value.get("started_at") or "", reverse=True):
        states = list(item.get("questions", {}).values())
        summaries.append({
            key: item.get(key) for key in (
                "run_id", "status", "started_at", "completed_at", "total", "skipped", "error",
                "effective_concurrency", "current_question", "performance",
            )
        } | {
            **_run_progress_fields(item),
        })
    return {"runs": summaries}


def _evaluate_single_question(question, run_id):
    """Evaluate a single benchmark question. Thread-safe worker function."""
    from backend.models.evaluation import BenchmarkEvaluationRecord

    started = time.perf_counter()
    started_at = _utc_timestamp()
    record = None
    try:
        with collect_stage_timings() as stage_timings:
            # Benchmark calls bypass production response cache, and never receive ground truth.
            result = run_agentic_rag(
                question=question.question,
                metadata_filter=None,
                workspace="enterprise",
                use_semantic_cache=False,
            )
        rag_elapsed_ms = (time.perf_counter() - started) * 1000.0
        artifacts = extract_rag_artifacts(result)
        latency_ms = artifacts["latency_ms"] if artifacts["latency_ms"] is not None else rag_elapsed_ms
        timings = stage_timings.snapshot()
        timings.update(artifacts.get("timings") or {})
        timings.update({
            "rag_time": round(rag_elapsed_ms, 3),
            "total_time": round((time.perf_counter() - started) * 1000.0, 3),
        })
        # Persist the exact RAG output before metric scoring. If scoring fails,
        # the answer, contexts, citations, source metadata, and reference remain
        # available for diagnosis and can be evaluated without another RAG call.
        record = BenchmarkEvaluationRecord(
            record_id=_new_record_id("bench"),
            benchmark_run_id=run_id,
            question_id=question.id,
            category=question.category,
            question=question.question,
            answer=artifacts["answer"],
            contexts=artifacts["contexts"],
            retrieved_contexts=artifacts["retrieved_contexts"],
            source_metadata=artifacts["source_metadata"],
            citations=artifacts["citations"],
            latency_ms=latency_ms,
            metrics=[],
            timestamp=_utc_timestamp(),
            difficulty=question.difficulty,
            expected_sources=list(question.expected_sources),
            ground_truth=question.ground_truth,
            source_reference=question.source_reference,
            cache_status="bypassed",
            status="failed",
            started_at=started_at,
            error="RAG completed; metric scoring is pending.",
            timings=timings,
            **evaluation_service.benchmark_provenance(),
        )
        persist_started = time.perf_counter()
        evaluation_service._persist_benchmark(record)
        timings["persistence_time"] = round((time.perf_counter() - persist_started) * 1000.0, 3)

        metric_started = time.perf_counter()
        metrics = build_metric_results(
            latency_ms=latency_ms,
            ground_truth=question.ground_truth,
            expected_sources=question.expected_sources,
            question=question.question,
            answer=artifacts["answer"],
            contexts=artifacts["contexts"],
            citations=artifacts["citations"],
        )
        context_recall = next((metric for metric in metrics if metric.metric_name == "context_recall"), None)
        logger.info(
            "benchmark_context_recall_evaluated",
            extra={
                "question_id": question.id,
                "evaluation_mode": "benchmark",
                "ground_truth_available": has_usable_ground_truth(question.ground_truth),
                "ground_truth_length": len(question.ground_truth or ""),
                "retrieved_context_available": bool(artifacts["contexts"]),
                "retrieved_context_count": len(artifacts["contexts"]),
                "context_recall_value": context_recall.score if context_recall else None,
                "context_recall_reason": context_recall.explanation if context_recall else "metric result missing",
            },
        )
        timings.update({
            "metric_time": round((time.perf_counter() - metric_started) * 1000.0, 3),
            "total_time": round((time.perf_counter() - started) * 1000.0, 3),
        })
        record.metrics = metrics
        record.status = "completed"
        record.error = None
        record.completed_at = _utc_timestamp()
        record.timings = timings
        evaluation_service._persist_benchmark(record)
        return {"success": True, "question_id": question.id, "record_id": record.record_id, "timings": record.timings}
    except Exception as e:
        logger.exception("benchmark_question_failed", extra={"question_id": question.id, "run_id": run_id})
        if record is not None:
            record.status = "failed"
            record.error = str(e)
            record.completed_at = _utc_timestamp()
            try:
                evaluation_service._persist_benchmark(record)
            except Exception:
                logger.exception("benchmark_artifact_persist_failed", extra={"question_id": question.id, "run_id": run_id})
        return {"success": False, "question_id": question.id, "error": str(e)}


def run_benchmark_evaluation(run_id: str, questions):
    """Run a durable benchmark with bounded submission and rate-limit backoff."""
    manifest = None
    run_clock = time.perf_counter()
    resource_before = _process_resource_snapshot()
    try:
        manifest = next((m for m in evaluation_service.list_run_manifests() if m.get("run_id") == run_id), None)
        if manifest is None:
            manifest = {
                "run_id": run_id,
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "completed_at": None,
                "total": len(questions),
                "skipped": 0,
                "effective_concurrency": max(1, settings.eval_max_concurrency),
                "questions": {
                    q.id: {
                        "status": "pending",
                        "started_at": None, "completed_at": None, "error": None, "attempts": 0,
                    }
                    for q in questions
                },
            }

        # A result saved just before a process stop is complete and must not rerun.
        saved = [r for r in evaluation_service.list_benchmark_records() if r.benchmark_run_id == run_id and r.status == "completed"]
        for record in saved:
            if record.question_id in manifest["questions"]:
                manifest["questions"][record.question_id].update({"status": "completed", "record_id": record.record_id, "error": None})
        pending = [q for q in questions if manifest["questions"].get(q.id, {}).get("status") != "completed"]
        for q in pending:
            manifest["questions"].setdefault(q.id, {"attempts": 0}).update({"status": "pending", "error": None})

        effective = max(1, min(settings.eval_max_concurrency, 4))
        completed = sum(1 for item in manifest["questions"].values() if item.get("status") == "completed")
        failed = 0
        evaluation_service.persist_run_manifest(manifest)

        def submit(executor, question):
            state = manifest["questions"][question.id]
            state.update({
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "completed_at": None,
                "error": None,
                "attempts": state.get("attempts", 0) + 1,
            })
            manifest["current_question"] = question.id
            manifest["active_workers"] = sum(1 for item in manifest["questions"].values() if item.get("status") == "running")
            evaluation_service.persist_run_manifest(manifest)
            with _benchmark_lock:
                if run_id in _benchmark_runs:
                    _benchmark_runs[run_id]["current_question"] = question.id
            return executor.submit(_evaluate_single_question, question, run_id)

        executor = ThreadPoolExecutor(max_workers=effective, thread_name_prefix="benchmark-eval")
        timed_out_futures = set()
        peak_pending_futures = 0
        peak_workers = 0
        try:
            question_iter = iter(pending)
            futures = {}
            while True:
                while len(futures) < effective:
                    try:
                        question = next(question_iter)
                    except StopIteration:
                        break
                    futures[submit(executor, question)] = {"question": question, "submitted": time.perf_counter()}
                    peak_pending_futures = max(peak_pending_futures, len(futures))
                    peak_workers = max(peak_workers, min(effective, len(futures)))
                    manifest["pending_futures"] = len(futures)
                if not futures:
                    break
                timeout_seconds = max(1, int(getattr(settings, "eval_question_timeout_seconds", 660)))
                nearest_deadline = min(meta["submitted"] + timeout_seconds for meta in futures.values())
                done, _ = wait(futures, timeout=max(0.0, nearest_deadline - time.perf_counter()), return_when=FIRST_COMPLETED)
                completed_futures = set(done)
                now = time.perf_counter()
                for future, meta in list(futures.items()):
                    if future not in completed_futures and now >= meta["submitted"] + timeout_seconds:
                        question = meta["question"]
                        future.cancel()
                        timed_out_futures.add(future)
                        futures.pop(future)
                        state = manifest["questions"][question.id]
                        state.update({"status": "timeout", "error": f"Question exceeded {timeout_seconds}s timeout", "completed_at": datetime.now(timezone.utc).isoformat()})
                        manifest["pending_futures"] = len(futures)
                        manifest["active_workers"] = sum(1 for item in manifest["questions"].values() if item.get("status") == "running")
                        manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
                        evaluation_service.persist_run_manifest(manifest)
                        failed += 1
                        with _benchmark_lock:
                            if run_id in _benchmark_runs:
                                _benchmark_runs[run_id].update({**_run_progress_fields(manifest), "current_question": None})
                for future in done:
                    meta = futures.pop(future, None)
                    if meta is None:
                        continue
                    question = meta["question"]
                    try:
                        result = future.result()
                    except Exception as exc:
                        result = {"success": False, "error": str(exc)}
                    state = manifest["questions"][question.id]
                    state["completed_at"] = datetime.now(timezone.utc).isoformat()
                    if result.get("success"):
                        state.update({"status": "completed", "record_id": result.get("record_id"), "error": None, "timings": result.get("timings", {})})
                        completed += 1
                        generation_ms = result.get("timings", {}).get("generation_time", 0.0)
                        if generation_ms > settings.eval_slow_generation_ms and effective > 1:
                            effective -= 1
                            manifest["effective_concurrency"] = effective
                    else:
                        error = result.get("error") or "Evaluation failed"
                        state.update({"status": "failed", "error": error})
                        failed += 1
                        if any(token in error.lower() for token in ("429", "rate limit", "throttl", "too many requests", "overloaded")) and effective > 1:
                            effective -= 1
                            manifest["effective_concurrency"] = effective
                    manifest["current_question"] = None
                    manifest["pending_futures"] = len(futures)
                    manifest["active_workers"] = sum(1 for item in manifest["questions"].values() if item.get("status") == "running")
                    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
                    evaluation_service.persist_run_manifest(manifest)
                    with _benchmark_lock:
                        if run_id in _benchmark_runs:
                            _benchmark_runs[run_id].update({
                                **_run_progress_fields(manifest),
                                "effective_concurrency": effective,
                                "current_question": None,
                            })
        finally:
            executor.shutdown(wait=not timed_out_futures, cancel_futures=bool(timed_out_futures))

        timeout_count = sum(1 for item in manifest["questions"].values() if item.get("status") == "timeout")
        terminal = "completed" if failed == 0 and timeout_count == 0 else "completed_with_failures"
        completed_at = datetime.now(timezone.utc).isoformat()
        execution_seconds = round(float(manifest.get("wall_time_seconds", 0.0)) + time.perf_counter() - run_clock, 3)
        run_records = [r for r in evaluation_service.list_benchmark_records() if r.benchmark_run_id == run_id]
        stage_names = ("embedding_time", "pinecone_time", "bm25_time", "hybrid_retrieval_time", "structured_retrieval_time", "cross_encoder_time", "reranking_time", "context_preparation_time", "planning_time", "retrieval_time", "generation_time", "database_persistence_time", "rag_time", "metric_time", "persistence_time")
        stage_averages = {}
        for name in stage_names:
            values = [r.timings[name] for r in run_records if name in r.timings]
            stage_averages[name] = round(sum(values) / len(values), 3) if values else None
        performance = {
            "wall_time_seconds": execution_seconds,
            "questions_per_minute": round(completed * 60 / execution_seconds, 3) if execution_seconds else None,
            "questions_per_hour": round(completed * 3600 / execution_seconds, 2) if execution_seconds else None,
            "seconds_per_question": round(execution_seconds / completed, 3) if completed else None,
            "p95_question_ms": (
                sorted(r.timings.get("total_time", r.latency_ms) for r in run_records)[max(0, int(len(run_records) * 0.95 + 0.999) - 1)]
                if run_records else None
            ),
            "stage_average_ms": stage_averages,
            "completed": completed,
            "failed": sum(1 for item in manifest["questions"].values() if item.get("status") == "failed"),
            "timeout": timeout_count,
            "not_answerable": sum(1 for item in manifest["questions"].values() if item.get("status") == "not_answerable"),
            "peak_active_workers": peak_workers,
            "peak_pending_futures": peak_pending_futures,
            "resource_before": resource_before,
            "resource_after": _process_resource_snapshot(),
            "sqlite_lock_errors": sum(1 for item in manifest["questions"].values() if "database is locked" in str(item.get("error", "")).lower() or "database is busy" in str(item.get("error", "")).lower()),
            "ollama_contention_errors": sum(1 for item in manifest["questions"].values() if any(term in str(item.get("error", "")).lower() for term in ("429", "rate limit", "throttl", "overloaded", "too many requests"))),
        }
        manifest.update({"status": terminal, "completed_at": completed_at, "effective_concurrency": effective, "current_question": None, "wall_time_seconds": execution_seconds, "performance": performance})
        evaluation_service.persist_run_manifest(manifest)
        with _benchmark_lock:
            if run_id in _benchmark_runs:
                _benchmark_runs[run_id].update({"status": terminal, "progress": sum(1 for item in manifest["questions"].values() if item.get("status") in {"completed", "failed", "timeout", "not_answerable"}), "evaluated": completed, "completed": completed, "failed": performance["failed"], "timeout": timeout_count, "not_answerable": performance["not_answerable"], "completed_at": completed_at, "effective_concurrency": effective, "performance": performance})
    except Exception as exc:
        logger.exception("benchmark_run_failed", extra={"run_id": run_id})
        completed_at = datetime.now(timezone.utc).isoformat()
        with _benchmark_lock:
            if run_id in _benchmark_runs:
                _benchmark_runs[run_id].update({"status": "interrupted", "error": str(exc), "completed_at": completed_at})
        if manifest is not None:
            manifest.update({"status": "interrupted", "error": str(exc), "completed_at": completed_at})
            evaluation_service.persist_run_manifest(manifest)
