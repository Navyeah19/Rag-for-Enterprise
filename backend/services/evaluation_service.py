"""Evaluation architecture for RAG1.

This module records benchmark and live query evaluations. It does not change
retrieval, embeddings, Pinecone, BM25, reranking, generation, caching, or chat.

Evaluation artifacts live under Evaluation/ (sibling of knowledge_base/) and
must never be embedded or indexed.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from backend.models.evaluation import (
    BenchmarkEvaluationRecord,
    BenchmarkQuestion,
    EvaluationMetricResult,
    LiveEvaluationArtifacts,
    LiveEvaluationRecord,
    has_usable_ground_truth_value,
)
from backend.services.evaluation_metrics import (
    aggregate_metric_results,
    compute_evaluation_metrics,
)
from backend.services.evaluation_timing import collect_stage_timings, timing_span
from backend.config import settings

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVALUATION_DIR = PROJECT_ROOT / "Evaluation"
DATASET_FILENAME = "evaluation_dataset.json"
DEFAULT_DATASET_PATH = EVALUATION_DIR / DATASET_FILENAME
DEFAULT_RESULTS_DIR = EVALUATION_DIR / "evaluation_results"
BENCHMARK_RESULTS_SUBDIR = "benchmark"
LIVE_RESULTS_SUBDIR = "live"
RUNS_SUBDIR = "runs"
LIVE_HISTORY_LIMIT = 50

RagAnswerFn = Callable[..., Mapping[str, Any]]


def evaluation_root() -> Path:
    return EVALUATION_DIR


def is_evaluation_artifact(path: str | Path) -> bool:
    """True when a path is inside Evaluation/ and must not be indexed."""
    try:
        candidate = Path(path).resolve()
        root = EVALUATION_DIR.resolve()
        return candidate == root or root in candidate.parents
    except OSError:
        return False


def raise_if_evaluation_artifact(path: str | Path) -> None:
    if is_evaluation_artifact(path):
        raise ValueError(
            f"Evaluation artifact must not be embedded or indexed: {path}"
        )


def has_usable_ground_truth(value: str | None) -> bool:
    return has_usable_ground_truth_value(value)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_record_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _atomic_write_text(path: Path, text: str) -> None:
    """Replace a JSON artifact with a unique temp file and retry transient Windows locks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp_path.write_text(text, encoding="utf-8")
        for attempt in range(6):
            try:
                os.replace(temp_path, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        temp_path.unlink(missing_ok=True)


def _as_text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    texts: list[str] = []
    for item in value:
        if item is None:
            continue
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, Mapping):
            text = (
                item.get("text")
                or item.get("content")
                or item.get("page_content")
                or item.get("retrieved_text")
                or item.get("chunk_text")
                or item.get("chunk")
                or item.get("preview")
            )
            source = (
                item.get("documentName")
                or item.get("filename")
                or item.get("source_file")
                or item.get("source")
            )
            if text and source:
                texts.append(f"{source}: {text}")
            elif text:
                texts.append(str(text))
            else:
                texts.append(json.dumps(item, ensure_ascii=False, default=str))
        else:
            text = (
                getattr(item, "text", None)
                or getattr(item, "page_content", None)
                or getattr(item, "chunk_text", None)
            )
            source = (
                getattr(item, "filename", None)
                or getattr(item, "document_name", None)
                or getattr(item, "source", None)
            )
            if text and source:
                texts.append(f"{source}: {text}")
            elif text:
                texts.append(str(text))
            else:
                texts.append(str(item))
    return texts


def _as_citation_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def extract_rag_artifacts(result: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a normal RAG response into answer/contexts/citations/latency."""
    contexts = result.get("retrieved_contexts")
    if contexts is None:
        contexts = result.get("contexts")
    if contexts is None and result.get("citation_details"):
        contexts = result.get("citation_details")
    if contexts is None and result.get("context") is not None:
        contexts = result["context"]

    citations = result.get("citations")
    if citations is None:
        citations = result.get("citation_details") or []

    latency = result.get("latency_ms")
    if latency is None:
        latency = result.get("latency")

    raw_contexts = _as_citation_list(contexts)
    source_metadata = []
    for item in raw_contexts:
        if isinstance(item, Mapping):
            metadata = item.get("metadata")
            provenance = {
                key: item[key]
                for key in (
                    "documentName", "filename", "source_file", "source_type", "page", "pageNumber",
                    "location", "section", "sheet_name", "row_number", "slide_number", "chunk_id",
                )
                if item.get(key) is not None
            }
            if isinstance(metadata, Mapping) and metadata:
                provenance["metadata"] = dict(metadata)
            if provenance:
                source_metadata.append(provenance)

    return {
        "answer": str(result.get("answer") or result.get("generated_answer") or ""),
        "contexts": _as_text_list(raw_contexts),
        "retrieved_contexts": raw_contexts,
        "source_metadata": source_metadata,
        "citations": _as_citation_list(citations),
        "latency_ms": float(latency) if latency is not None else None,
        "cache_status": result.get("cache_status") or ("hit" if result.get("agent_action") == "semantic_cache_hit" else "unknown"),
        "timings": dict(result.get("timings") or {}),
    }


def capture_live_evaluation_artifacts(
    *,
    query: str,
    response: Mapping[str, Any],
    response_latency_ms: float | None,
    request_id: str | None = None,
    conversation_id: str | None = None,
    answer: str | None = None,
    retrieved_contexts: Any = None,
    citations: Any = None,
    ground_truth: str | None = None,
) -> LiveEvaluationArtifacts:
    """Capture artifacts from the completed production response, without RAG calls."""
    normalized = extract_rag_artifacts(response)
    if retrieved_contexts is None:
        retrieved_contexts = response.get("retrieved_contexts")
    if retrieved_contexts is None:
        retrieved_contexts = response.get("citation_details")
    if retrieved_contexts is None:
        retrieved_contexts = response.get("contexts")
    if retrieved_contexts is None:
        retrieved_contexts = response.get("context")
    if retrieved_contexts is None:
        retrieved_contexts = []
    if citations is None:
        citations = response.get("citations")
    if citations is None:
        citations = response.get("citation_details") or []

    timings = dict(response.get("timings") or {})
    if response_latency_ms is None:
        response_latency_ms = response.get("response_latency_ms")
    if response_latency_ms is None:
        response_latency_ms = response.get("latency_ms")
    if response_latency_ms is not None:
        timings["total_time"] = float(response_latency_ms)

    raw_contexts = _as_citation_list(retrieved_contexts)
    source_metadata = response.get("source_metadata")
    if source_metadata is None:
        source_metadata = []
        for item in raw_contexts:
            if isinstance(item, Mapping):
                metadata = item.get("metadata")
                provenance = {
                    key: item[key]
                    for key in (
                        "documentName", "filename", "source_file", "source_type", "page", "pageNumber",
                        "location", "section", "sheet_name", "row_number", "slide_number", "chunk_id",
                    )
                    if item.get(key) is not None
                }
            else:
                metadata = getattr(item, "metadata", None)
                provenance = {
                    key: getattr(item, key, None)
                    for key in (
                        "documentName", "filename", "source_file", "source_type", "page", "pageNumber",
                        "location", "section", "sheet_name", "row_number", "slide_number", "chunk_id",
                    )
                    if getattr(item, key, None) is not None
                }
            if isinstance(metadata, Mapping) and metadata:
                provenance["metadata"] = dict(metadata)
            if provenance:
                source_metadata.append(provenance)

    if "retrieval_time" in timings:
        retrieval_ms = timings["retrieval_time"]
    else:
        retrieval_ms = response.get("retrieval_latency_ms")
    if "generation_time" in timings:
        generation_ms = timings["generation_time"]
    else:
        generation_ms = response.get("generation_latency_ms")

    return LiveEvaluationArtifacts(
        query=query,
        answer=answer if answer is not None else normalized["answer"],
        retrieved_contexts=raw_contexts,
        retrieval_context_text=(
            response["retrieval_context_text"]
            if response.get("retrieval_context_text") is not None
            else (response.get("context") if isinstance(response.get("context"), str) else None)
        ),
        source_metadata=list(source_metadata or []),
        citations=_as_citation_list(citations),
        retrieval_latency_ms=float(retrieval_ms) if retrieval_ms is not None else None,
        generation_latency_ms=float(generation_ms) if generation_ms is not None else None,
        response_latency_ms=float(response_latency_ms) if response_latency_ms is not None else None,
        cache_status=(
            response.get("cache_status")
            or ("hit" if response.get("agent_action") == "semantic_cache_hit" else "unknown")
        ),
        cache_similarity=(
            float(response["cache_similarity"])
            if response.get("cache_similarity") is not None
            else None
        ),
        timings=timings,
        request_id=request_id,
        conversation_id=conversation_id,
        ground_truth=ground_truth,
    )


def build_metric_results(
    *,
    latency_ms: float | None,
    ground_truth: str | None,
    expected_sources: Sequence[Any] | None = None,
    question: str = "",
    answer: str = "",
    contexts: Sequence[str] | None = None,
    citations: Sequence[Any] | None = None,
) -> list[EvaluationMetricResult]:
    """Score metrics from RAG artifacts. Ground truth is used only here, after answering."""
    return compute_evaluation_metrics(
        question=question,
        answer=answer,
        contexts=list(contexts or []),
        citations=list(citations or []),
        latency_ms=float(latency_ms) if latency_ms is not None else None,
        ground_truth=ground_truth,
        expected_sources=expected_sources,
    )


def load_benchmark_questions(dataset_path: str | Path | None = None) -> list[BenchmarkQuestion]:
    path = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET_PATH
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw_questions = payload if isinstance(payload, list) else payload.get("questions", [])
    questions: list[BenchmarkQuestion] = []
    for item in raw_questions:
        questions.append(
            BenchmarkQuestion(
                id=str(item["id"]),
                category=str(item.get("category") or "unknown"),
                question=str(item["question"]),
                ground_truth=item.get("ground_truth"),
                expected_sources=list(item.get("expected_sources") or []),
                difficulty=str(item.get("difficulty") or "medium"),
                ground_truth_status=item.get("ground_truth_status"),
            )
        )
    return questions


def call_rag_like_user(answer_fn: RagAnswerFn, question: str) -> Mapping[str, Any]:
    """Invoke the RAG exactly as a user query: question only, no ground truth."""
    return answer_fn(question)


class EvaluationService:
    """Persist benchmark and live evaluations in separate result stores."""

    def __init__(
        self,
        dataset_path: str | Path | None = None,
        results_dir: str | Path | None = None,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        self.dataset_path = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET_PATH
        self.results_dir = Path(results_dir) if results_dir is not None else DEFAULT_RESULTS_DIR
        self.benchmark_dir = self.results_dir / BENCHMARK_RESULTS_SUBDIR
        self.live_dir = self.results_dir / LIVE_RESULTS_SUBDIR
        self.runs_dir = self.results_dir / RUNS_SUBDIR
        self._executor = executor
        self._owned_executor = False
        self._live_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="live-evaluation")
        self._live_queue_slots = threading.BoundedSemaphore(50)
        self.benchmark_dir.mkdir(parents=True, exist_ok=True)
        self.live_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    build_metric_results = staticmethod(build_metric_results)

    def load_benchmark_questions(self) -> list[BenchmarkQuestion]:
        return load_benchmark_questions(self.dataset_path)

    def get_benchmark_question(self, question_id: str) -> BenchmarkQuestion:
        for item in self.load_benchmark_questions():
            if item.id == question_id:
                return item
        raise KeyError(f"Unknown benchmark question id: {question_id}")

    def is_benchmark_query(self, query: str) -> bool:
        needle = query.strip()
        return any(item.question.strip() == needle for item in self.load_benchmark_questions())

    def _persist_benchmark(self, record: BenchmarkEvaluationRecord) -> Path:
        path = self.benchmark_dir / f"{record.record_id}.json"
        _atomic_write_text(path, record.model_dump_json(indent=2))
        return path

    def _persist_live(self, record: LiveEvaluationRecord) -> Path:
        path = self.live_dir / f"{record.record_id}.json"
        _atomic_write_text(path, record.model_dump_json(indent=2))
        self._prune_live_history()
        return path

    def _prune_live_history(self) -> None:
        files = sorted(self.live_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files[LIVE_HISTORY_LIMIT:]:
            path.unlink(missing_ok=True)

    def persist_run_manifest(self, manifest: dict[str, Any]) -> Path:
        path = self.runs_dir / f"{manifest['run_id']}.json"
        _atomic_write_text(path, json.dumps(manifest, ensure_ascii=False, indent=2))
        return path

    def list_run_manifests(self) -> list[dict[str, Any]]:
        manifests = []
        for path in self.runs_dir.glob("*.json"):
            try:
                manifests.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                logger.warning("evaluation_run_manifest_unreadable", extra={"path": str(path)})
        return sorted(manifests, key=lambda item: item.get("updated_at") or item.get("started_at") or "", reverse=True)

    def list_benchmark_records(self, run_id: str | None = None, deduplicate: bool = True) -> list[BenchmarkEvaluationRecord]:
        records: list[BenchmarkEvaluationRecord] = []
        if not self.benchmark_dir.exists():
            return records
        for path in sorted(self.benchmark_dir.glob("*.json")):
            try:
                rec = BenchmarkEvaluationRecord.model_validate_json(path.read_text(encoding="utf-8"))
                if run_id is None or rec.benchmark_run_id == run_id:
                    records.append(rec)
            except Exception:
                pass

        if deduplicate and run_id is not None:
            by_qid: dict[str, BenchmarkEvaluationRecord] = {}
            def _rank(r: BenchmarkEvaluationRecord):
                return (1 if r.status == "completed" else 0, r.completed_at or r.started_at or r.timestamp or "")
            for r in sorted(records, key=_rank):
                by_qid[r.question_id] = r
            records = list(by_qid.values())

        return sorted(records, key=lambda r: r.started_at or r.timestamp, reverse=True)

    def list_live_records(self) -> list[LiveEvaluationRecord]:
        records: list[LiveEvaluationRecord] = []
        if not self.live_dir.exists():
            return records
        for path in sorted(self.live_dir.glob("*.json")):
            try:
                records.append(LiveEvaluationRecord.model_validate_json(path.read_text(encoding="utf-8")))
            except Exception:
                logger.exception("LIVE_EVAL_RECORD_READ_FAILED", extra={"path": str(path)})
        return sorted(records, key=lambda r: r.started_at or r.timestamp, reverse=True)[:LIVE_HISTORY_LIMIT]

    def evaluate_benchmark_question(
        self,
        item: BenchmarkQuestion,
        answer_fn: RagAnswerFn,
        persist: bool = True,
        benchmark_run_id: str | None = None,
    ) -> BenchmarkEvaluationRecord:
        started_at = _utc_timestamp()
        started = time.perf_counter()
        with collect_stage_timings() as stage_timings:
            rag_started = time.perf_counter()
            raw = call_rag_like_user(answer_fn, item.question)
            rag_elapsed_ms = (time.perf_counter() - rag_started) * 1000.0
        artifacts = extract_rag_artifacts(raw)
        latency_ms = artifacts["latency_ms"] if artifacts["latency_ms"] is not None else rag_elapsed_ms
        metric_started = time.perf_counter()
        metrics = build_metric_results(
            latency_ms=latency_ms,
            ground_truth=item.ground_truth,
            expected_sources=item.expected_sources,
            question=item.question,
            answer=artifacts["answer"],
            contexts=artifacts["contexts"],
            citations=artifacts["citations"],
        )
        metric_elapsed_ms = (time.perf_counter() - metric_started) * 1000.0
        timings = stage_timings.snapshot()
        timings.update({
            "rag_time": round(rag_elapsed_ms, 3),
            "metric_time": round(metric_elapsed_ms, 3),
            "total_time": round((time.perf_counter() - started) * 1000.0, 3),
        })
        record_id = _new_record_id("bench")
        record = BenchmarkEvaluationRecord(
            record_id=record_id,
            question_id=item.id,
            category=item.category,
            question=item.question,
            answer=artifacts["answer"],
            contexts=artifacts["contexts"],
            citations=artifacts["citations"],
            latency_ms=latency_ms,
            metrics=metrics,
            timestamp=_utc_timestamp(),
            difficulty=item.difficulty,
            expected_sources=list(item.expected_sources),
            ground_truth=item.ground_truth,
            cache_status=artifacts["cache_status"],
            benchmark_run_id=benchmark_run_id,
            started_at=started_at,
            completed_at=_utc_timestamp(),
            timings=timings,
        )
        if persist:
            persist_started = time.perf_counter()
            self._persist_benchmark(record)
            record.timings["persistence_time"] = round((time.perf_counter() - persist_started) * 1000.0, 3)
            self._persist_benchmark(record)
        return record

    def run_benchmark(
        self,
        answer_fn: RagAnswerFn,
        question_ids: Sequence[str] | None = None,
        persist: bool = True,
    ) -> list[BenchmarkEvaluationRecord]:
        items = list(self.load_benchmark_questions())
        if question_ids is not None:
            wanted = set(question_ids)
            items = [item for item in items if item.id in wanted]
        concurrency = max(1, settings.eval_max_concurrency)
        if concurrency == 1 or len(items) < 2:
            return [self.evaluate_benchmark_question(item, answer_fn, persist=persist) for item in items]
        records_by_id: dict[str, BenchmarkEvaluationRecord] = {}
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="benchmark-eval") as pool:
            iterator = iter(items)
            futures = {}
            while True:
                while len(futures) < concurrency:
                    try:
                        item = next(iterator)
                    except StopIteration:
                        break
                    futures[pool.submit(self.evaluate_benchmark_question, item, answer_fn, persist)] = item.id
                if not futures:
                    break
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in done:
                    question_id = futures.pop(future)
                    records_by_id[question_id] = future.result()
        return [records_by_id[item.id] for item in items]

    def evaluate_live(
        self,
        query: str | None = None,
        generated_answer: str | None = None,
        retrieved_contexts: Sequence[Any] | None = None,
        citations: Sequence[Any] | None = None,
        latency_ms: float | None = None,
        ground_truth: str | None = None,
        expected_sources: Sequence[Any] | None = None,
        persist: bool = True,
        add_to_benchmark: bool = False,
        request_id: str | None = None,
        conversation_id: str | None = None,
        timings: Mapping[str, float] | None = None,
        artifact: LiveEvaluationArtifacts | None = None,
    ) -> LiveEvaluationRecord:
        """Record a completed user query. Does not call the RAG.

        Designed to run after the user-facing response is already produced so
        evaluation adds no latency to chat. Pass the captured artifacts here,
        or use ``evaluate_live_async`` to persist off the request thread.

        Live queries are never written to evaluation_dataset.json.
        """
        if add_to_benchmark:
            raise ValueError("Live queries must not be added to the benchmark dataset.")

        if artifact is None:
            artifact = capture_live_evaluation_artifacts(
                query=query or "",
                response={
                    "answer": generated_answer or "",
                    "retrieved_contexts": retrieved_contexts,
                    "citations": citations,
                    "timings": dict(timings or {}),
                },
                response_latency_ms=latency_ms,
                request_id=request_id,
                conversation_id=conversation_id,
                ground_truth=ground_truth,
            )
            artifact.expected_sources = list(expected_sources) if expected_sources is not None else None

        metric_contexts = _as_text_list(artifact.retrieved_contexts)
        if not metric_contexts and artifact.retrieval_context_text:
            metric_contexts = [artifact.retrieval_context_text]

        metrics = build_metric_results(
            latency_ms=artifact.response_latency_ms,
            ground_truth=artifact.ground_truth,
            expected_sources=artifact.expected_sources,
            question=artifact.query,
            answer=artifact.answer,
            contexts=metric_contexts,
            citations=artifact.citations,
        )

        record_id = _new_record_id("live")
        record = LiveEvaluationRecord(
            record_id=record_id,
            evaluation_id=record_id,
            query=artifact.query,
            answer=artifact.answer,
            generated_answer=artifact.answer,
            contexts=metric_contexts,
            retrieved_contexts=artifact.retrieved_contexts,
            retrieval_context_text=artifact.retrieval_context_text,
            source_metadata=artifact.source_metadata,
            citations=artifact.citations,
            latency_ms=artifact.response_latency_ms,
            retrieval_latency_ms=artifact.retrieval_latency_ms,
            generation_latency_ms=artifact.generation_latency_ms,
            response_latency_ms=artifact.response_latency_ms,
            cache_status=artifact.cache_status,
            cache_similarity=artifact.cache_similarity,
            metrics=metrics,
            metric_results=metrics,
            timestamp=_utc_timestamp(),
            ground_truth=artifact.ground_truth,
            expected_sources=artifact.expected_sources,
            request_id=artifact.request_id,
            conversation_id=artifact.conversation_id,
            status="completed",
            started_at=_utc_timestamp(),
            completed_at=_utc_timestamp(),
            timings=dict(artifact.timings),
        )
        if persist:
            self._persist_live(record)
        return record

    def evaluate_live_async(self, **kwargs: Any) -> Future:
        """Persist a live evaluation on a worker thread after chat has returned."""
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rag-eval")
            self._owned_executor = True
        return self._executor.submit(self.evaluate_live, **kwargs)

    def queue_live_evaluation(self, **kwargs: Any) -> tuple[LiveEvaluationRecord, Future]:
        """Persist a pending live record and score it away from the chat worker."""
        artifact = kwargs.get("artifact")
        if not isinstance(artifact, LiveEvaluationArtifacts):
            legacy_timings = dict(kwargs.get("timings") or {})
            response_latency = kwargs.get("response_latency_ms", kwargs.get("latency_ms"))
            response = {
                "answer": kwargs.get("generated_answer") or "",
                "retrieved_contexts": kwargs.get("retrieved_contexts"),
                "retrieval_context_text": kwargs.get("retrieval_context_text"),
                "source_metadata": kwargs.get("source_metadata"),
                "citations": kwargs.get("citations"),
                "timings": legacy_timings,
                "retrieval_latency_ms": kwargs.get("retrieval_latency_ms"),
                "generation_latency_ms": kwargs.get("generation_latency_ms"),
            }
            artifact = capture_live_evaluation_artifacts(
                query=str(kwargs.get("query") or ""),
                response=response,
                response_latency_ms=response_latency,
                request_id=kwargs.get("request_id"),
                conversation_id=kwargs.get("conversation_id"),
                ground_truth=kwargs.get("ground_truth"),
            )
            artifact.expected_sources = list(kwargs["expected_sources"]) if kwargs.get("expected_sources") is not None else None
        logger.info(
            "LIVE_EVAL_TRIGGERED",
            extra={
                "request_id": artifact.request_id,
                "conversation_id": artifact.conversation_id,
                "query_chars": len(artifact.query),
            },
        )
        started_at = _utc_timestamp()
        record = LiveEvaluationRecord(
            record_id=_new_record_id("live"),
            query=artifact.query,
            answer=artifact.answer,
            generated_answer=artifact.answer,
            contexts=(
                _as_text_list(artifact.retrieved_contexts)
                or ([artifact.retrieval_context_text] if artifact.retrieval_context_text else [])
            ),
            retrieved_contexts=artifact.retrieved_contexts,
            retrieval_context_text=artifact.retrieval_context_text,
            source_metadata=artifact.source_metadata,
            citations=artifact.citations,
            latency_ms=artifact.response_latency_ms,
            retrieval_latency_ms=artifact.retrieval_latency_ms,
            generation_latency_ms=artifact.generation_latency_ms,
            response_latency_ms=artifact.response_latency_ms,
            cache_status=artifact.cache_status,
            cache_similarity=artifact.cache_similarity,
            metrics=[],
            metric_results=[],
            timestamp=started_at,
            ground_truth=artifact.ground_truth,
            expected_sources=artifact.expected_sources,
            request_id=artifact.request_id,
            conversation_id=artifact.conversation_id,
            status="evaluating",
            started_at=started_at,
            timings=dict(artifact.timings),
        )
        record.evaluation_id = record.record_id
        if not record.contexts and artifact.retrieval_context_text:
            record.contexts = [artifact.retrieval_context_text]
        self._persist_live(record)
        logger.info(
            "LIVE_EVAL_JOB_CREATED",
            extra={"job_id": record.record_id, "request_id": record.request_id},
        )
        if not self._live_queue_slots.acquire(blocking=False):
            failed = record.model_copy(update={
                "status": "failed",
                "completed_at": _utc_timestamp(),
                "error": "Live evaluation queue is full; the user response was not affected.",
            })
            self._persist_live(failed)
            logger.error(
                "LIVE_EVAL_QUEUE_FULL",
                extra={"job_id": record.record_id, "request_id": record.request_id},
            )
            future = Future()
            future.set_result(failed)
            return failed, future
        try:
            future = self._live_executor.submit(self._finish_live_evaluation, record, artifact)
            future.add_done_callback(lambda _: self._live_queue_slots.release())
        except Exception as exc:
            self._live_queue_slots.release()
            failed = record.model_copy(update={"status": "failed", "completed_at": _utc_timestamp(), "error": str(exc)})
            self._persist_live(failed)
            logger.exception(
                "LIVE_EVAL_JOB_SUBMISSION_FAILED",
                extra={"job_id": record.record_id, "request_id": record.request_id},
            )
            future = Future()
            future.set_result(failed)
            return failed, future
        return record, future

    def _finish_live_evaluation(
        self,
        pending: LiveEvaluationRecord,
        artifact: LiveEvaluationArtifacts,
    ) -> LiveEvaluationRecord:
        try:
            logger.info(
                "LIVE_EVAL_WORKER_STARTED",
                extra={"job_id": pending.record_id, "request_id": pending.request_id},
            )
            logger.info(
                "LIVE_EVAL_INPUT_RECEIVED",
                extra={
                    "job_id": pending.record_id,
                    "request_id": pending.request_id,
                    "query_chars": len(pending.query),
                    "answer_chars": len(pending.answer),
                    "context_count": len(pending.contexts),
                    "citation_count": len(pending.citations),
                    "retrieval_latency_ms": artifact.retrieval_latency_ms,
                    "generation_latency_ms": artifact.generation_latency_ms,
                    "total_latency_ms": artifact.response_latency_ms,
                    "retrieved_context_count": len(artifact.retrieved_contexts),
                    "source_metadata_count": len(artifact.source_metadata),
                    "has_reference": has_usable_ground_truth(artifact.ground_truth),
                },
            )
            started = time.perf_counter()
            logger.info(
                "LIVE_EVAL_METRICS_STARTED",
                extra={"job_id": pending.record_id, "request_id": pending.request_id},
            )
            complete = self.evaluate_live(artifact=artifact, persist=False)
            logger.info(
                "LIVE_EVAL_METRICS_COMPLETED",
                extra={
                    "job_id": pending.record_id,
                    "request_id": pending.request_id,
                    "metric_count": len(complete.metrics),
                    "metric_statuses": {metric.metric_name: metric.status for metric in complete.metrics},
                },
            )
            complete.record_id = pending.record_id
            complete.evaluation_id = pending.record_id
            complete.request_id = pending.request_id
            complete.conversation_id = pending.conversation_id
            complete.status = "completed"
            complete.started_at = pending.started_at
            complete.completed_at = _utc_timestamp()
            complete.timings = {**pending.timings, "metric_time": round((time.perf_counter() - started) * 1000.0, 3)}
            self._persist_live(complete)
            logger.info(
                "LIVE_EVAL_RESULT_SAVED",
                extra={
                    "job_id": complete.record_id,
                    "request_id": complete.request_id,
                    "status": complete.status,
                    "path": str(self.live_dir / f"{complete.record_id}.json"),
                },
            )
            return complete
        except Exception as exc:
            logger.exception(
                "LIVE_EVAL_WORKER_FAILED",
                extra={"job_id": pending.record_id, "request_id": pending.request_id},
            )
            failed = pending.model_copy(update={
                "status": "failed",
                "completed_at": _utc_timestamp(),
                "error": str(exc),
            })
            try:
                self._persist_live(failed)
            except Exception:
                logger.exception(
                    "LIVE_EVAL_FAILURE_RECORD_SAVE_FAILED",
                    extra={"job_id": pending.record_id, "request_id": pending.request_id},
                )
            return failed

    def aggregate_benchmark(self, run_id: str | None = None) -> dict[str, Any]:
        """Aggregate one benchmark run's persisted records. N/A scores are excluded from averages.

        Averaging over every persisted record mixes runs: a question evaluated
        both before and after a pipeline change would contribute its old and its
        new score to the same number. Without an explicit ``run_id`` this reads
        the newest completed run from the run manifests and falls back to the
        newest manifest of any status, so the aggregate always describes a
        single, identifiable run.
        """
        if run_id is None:
            manifests = self.list_run_manifests()
            for wanted in ("completed", "completed_with_failures"):
                match = next((m for m in manifests if m.get("status") == wanted), None)
                if match:
                    run_id = match.get("run_id")
                    break
            else:
                run_id = manifests[0].get("run_id") if manifests else None
        return aggregate_metric_results(self.list_benchmark_records(run_id=run_id))

    def aggregate_live(self) -> dict[str, Any]:
        return aggregate_metric_results(self.list_live_records())

    def shutdown(self) -> None:
        self._live_executor.shutdown(wait=False, cancel_futures=True)
        if self._owned_executor and self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None
            self._owned_executor = False


evaluation_service = EvaluationService()


def schedule_live_evaluation(**kwargs: Any) -> Future | None:
    """Queue live evaluation after the user-facing answer is already produced.

    Failures are logged and never raised into the chat path. Live queries are
    not written to evaluation_dataset.json.
    """
    try:
        record, future = evaluation_service.queue_live_evaluation(**kwargs)
        future.live_evaluation_id = record.record_id
        return future
    except Exception:
        artifact = kwargs.get("artifact")
        logger.exception(
            "LIVE_EVAL_TRIGGER_FAILED",
            extra={
                "request_id": getattr(artifact, "request_id", kwargs.get("request_id")),
                "conversation_id": getattr(artifact, "conversation_id", kwargs.get("conversation_id")),
            },
        )
        return None
