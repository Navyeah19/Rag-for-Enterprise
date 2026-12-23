"""Evaluation architecture for RAG1.

This module records benchmark and live query evaluations. It does not change
retrieval, embeddings, Pinecone, BM25, reranking, generation, caching, or chat.

Evaluation artifacts live under Evaluation/ (sibling of knowledge_base/) and
must never be embedded or indexed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from functools import lru_cache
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
    EVALUATION_METHODOLOGY_VERSION,
    aggregate_metric_results,
    compute_evaluation_metrics,
)
from backend.services.evaluation_timing import collect_stage_timings, timing_span
from backend.config import settings

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVALUATION_DIR = PROJECT_ROOT / "Evaluation"
PDF_DATASET_FILENAME = "Querya_New_Dataset_300_Test_Questions.pdf"
# Kept for custom JSON fixtures and the derived audit mirror; production defaults to the PDF.
DATASET_FILENAME = "evaluation_dataset.json"
DEFAULT_DATASET_PATH = EVALUATION_DIR / PDF_DATASET_FILENAME
GROUND_TRUTH_REFERENCE_FILENAME = "reference_answers_300.json"
DEFAULT_GROUND_TRUTH_REFERENCE_PATH = EVALUATION_DIR / "ground_truth" / GROUND_TRUTH_REFERENCE_FILENAME
DEFAULT_RESULTS_DIR = EVALUATION_DIR / "evaluation_results"
BENCHMARK_RESULTS_SUBDIR = "benchmark"
LIVE_RESULTS_SUBDIR = "live"
RUNS_SUBDIR = "runs"
LIVE_HISTORY_LIMIT = 50

# Dashboard reads happen far more often than evaluation artifacts change. Each
# cache entry is validated against file timestamps/sizes on every read, so a
# completed run, a new live record, or an edited dataset invalidates itself
# without a manual purge or a time-based staleness window.
_CACHE_LOCK = threading.Lock()
_DATASET_CACHE: dict[str, tuple[tuple, list[BenchmarkQuestion]]] = {}
_MANIFEST_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}
_METRIC_RECORD_CACHE: dict[tuple[str, str | None, bool], tuple[tuple, list[dict[str, Any]]]] = {}
_LIVE_RECORD_CACHE: dict[str, tuple[tuple, list[LiveEvaluationRecord]]] = {}
_DATASET_CACHE_LIMIT = 4
_MANIFEST_CACHE_LIMIT = 256
_METRIC_RECORD_CACHE_LIMIT = 8
_LIVE_RECORD_CACHE_LIMIT = 2

RagAnswerFn = Callable[..., Mapping[str, Any]]


def _path_signature(path: Path) -> tuple[Any, ...]:
    try:
        stat = path.stat()
    except OSError:
        return ("missing",)
    return (stat.st_mtime_ns, stat.st_size, getattr(stat, "st_ino", 0))


def _directory_signature(directory: Path) -> tuple[Any, ...]:
    try:
        entries = []
        for path in directory.glob("*.json"):
            stat = path.stat()
            entries.append((path.name, stat.st_mtime_ns, stat.st_size))
    except OSError:
        return ("missing",)
    return tuple(sorted(entries))


def _cache_lookup(cache: dict, key: Any, signature: tuple[Any, ...]):
    with _CACHE_LOCK:
        cached = cache.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    return None


def _cache_store(cache: dict, key: Any, signature: tuple[Any, ...], value: Any, limit: int) -> None:
    with _CACHE_LOCK:
        cache[key] = (signature, value)
        while len(cache) > limit:
            cache.pop(next(iter(cache)))


def invalidate_evaluation_caches() -> None:
    """Drop cached dashboard reads. Signatures already handle file changes."""
    with _CACHE_LOCK:
        _DATASET_CACHE.clear()
        _MANIFEST_CACHE.clear()
        _METRIC_RECORD_CACHE.clear()
        _LIVE_RECORD_CACHE.clear()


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
        answer_provider=response.get("provider_used"),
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
    """Load the canonical question bank from its PDF, or a supplied JSON fixture.

    The PDF is the runtime source of truth. JSON paths remain supported only for
    isolated tests and import tooling; production endpoints use the default PDF.
    """
    path = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET_PATH
    resolved = path.resolve()
    is_default = resolved == DEFAULT_DATASET_PATH.resolve()
    signature_parts: list[tuple[Any, ...]] = [_path_signature(path)]
    if is_default and path.suffix.casefold() == ".pdf":
        signature_parts.append(_path_signature(DEFAULT_GROUND_TRUTH_REFERENCE_PATH))
        signature_parts.append(_path_signature(EVALUATION_DIR / "Querya_Ground_Truth_Answers_300.pdf"))
    signature = tuple(signature_parts)
    cache_key = str(resolved)
    cached = _cache_lookup(_DATASET_CACHE, cache_key, signature)
    if cached is not None:
        return [question.model_copy() for question in cached]

    if path.suffix.casefold() == ".pdf":
        if not path.is_file():
            raise FileNotFoundError(
                f"Evaluation question PDF was not found: {path.resolve()}"
            )
        raw_questions = _extract_pdf_benchmark_questions(path)
        if is_default:
            raw_questions = _attach_reference_answers(raw_questions)
    else:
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
                source_reference=item.get("source_reference"),
            )
        )
    ids = [question.id for question in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("Evaluation dataset contains duplicate question IDs.")
    _cache_store(_DATASET_CACHE, cache_key, signature, questions, _DATASET_CACHE_LIMIT)
    return [question.model_copy() for question in questions]


def _attach_reference_answers(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join the question-only PDF with its separately checksummed reference key."""
    reference_path = DEFAULT_GROUND_TRUTH_REFERENCE_PATH
    ground_truth_pdf = EVALUATION_DIR / "Querya_Ground_Truth_Answers_300.pdf"
    if not reference_path.is_file():
        raise FileNotFoundError(
            f"Evaluation reference answers were not found: {reference_path.resolve()}"
        )
    if not ground_truth_pdf.is_file():
        raise FileNotFoundError(
            f"Ground-truth source PDF was not found: {ground_truth_pdf.resolve()}"
        )

    payload = json.loads(reference_path.read_text(encoding="utf-8"))
    metadata = payload.get("metadata") or {}
    actual_reference_pdf_hash = hashlib.sha256(ground_truth_pdf.read_bytes()).hexdigest()
    actual_question_pdf_hash = hashlib.sha256(DEFAULT_DATASET_PATH.read_bytes()).hexdigest()
    if metadata.get("ground_truth_pdf_sha256") != actual_reference_pdf_hash:
        raise ValueError("Ground-truth PDF checksum differs from the validated reference dataset.")
    if metadata.get("question_pdf_sha256") != actual_question_pdf_hash:
        raise ValueError("Question PDF checksum differs from the validated reference dataset.")
    pdf_references = _extract_pdf_ground_truth_references(
        str(ground_truth_pdf.resolve()), actual_reference_pdf_hash
    )

    references = payload.get("questions")
    if not isinstance(references, list):
        raise ValueError("Validated ground-truth dataset must contain a questions list.")
    reference_ids = [str(item.get("id", "")) for item in references]
    question_ids = [str(item.get("id", "")) for item in questions]
    expected_ids = [f"Q{number:03d}" for number in range(1, 301)]
    if reference_ids != expected_ids or len(set(reference_ids)) != len(reference_ids):
        raise ValueError("Ground-truth references must contain unique IDs Q001 through Q300 in order.")
    if question_ids != expected_ids:
        raise ValueError("Question bank must contain Q001 through Q300 before references are joined.")

    by_id = {item["id"]: item for item in references}
    for question in questions:
        reference = by_id[question["id"]]
        if reference.get("question") != question.get("question"):
            raise ValueError(f"Question text mismatch between PDFs for {question['id']}.")
        if reference.get("category") != question.get("category"):
            raise ValueError(f"Question category mismatch between PDFs for {question['id']}.")
        pdf_reference = pdf_references[question["id"]]
        if reference.get("ground_truth") != pdf_reference["ground_truth"]:
            raise ValueError(f"Ground-truth answer differs from the source PDF for {question['id']}.")
        if reference.get("source_reference") != pdf_reference["source_reference"]:
            raise ValueError(f"Ground-truth source reference differs from the source PDF for {question['id']}.")
        if not str(pdf_reference["ground_truth"]).strip():
            raise ValueError(f"Ground-truth answer is empty for {question['id']}.")
        if not str(pdf_reference["source_reference"]).strip():
            raise ValueError(f"Ground-truth source reference is empty for {question['id']}.")
        if not isinstance(reference.get("expected_sources"), list) or not reference["expected_sources"]:
            raise ValueError(f"Expected-source mapping is missing for {question['id']}.")
        question.update({
            "ground_truth": pdf_reference["ground_truth"],
            "source_reference": pdf_reference["source_reference"],
            "expected_sources": reference["expected_sources"],
            "ground_truth_status": reference.get("ground_truth_status"),
        })
    return questions


@lru_cache(maxsize=2)
def _extract_pdf_ground_truth_references(
    path_string: str, expected_sha256: str
) -> dict[str, dict[str, str]]:
    """Extract the 300 answers and source references directly from the answer PDF."""
    path = Path(path_string)
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha256:
        raise ValueError("Ground-truth PDF changed while its references were being loaded.")
    try:
        from pypdf import PdfReader
    except ModuleNotFoundError as exc:  # pragma: no cover - dependency is part of app runtime
        if exc.name != "pypdf":
            raise
        raise RuntimeError(
            "The backend Python environment is missing pypdf, required to load evaluation reference answers."
        ) from exc

    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    answer_labels = list(re.finditer(r"Ground-truth answer:", text))
    source_labels = list(re.finditer(r"Source reference:", text))
    if len(answer_labels) != 300 or len(source_labels) != 300:
        raise ValueError(
            "Ground-truth PDF must contain exactly 300 answers and 300 source references; "
            f"found {len(answer_labels)} answers and {len(source_labels)} references."
        )

    def normalize(value: str) -> str:
        return re.sub(r"\s+", " ", value or "").strip()

    references: dict[str, dict[str, str]] = {}
    for index, (answer_label, source_label) in enumerate(zip(answer_labels, source_labels)):
        question_id = f"Q{index + 1:03d}"
        next_answer = answer_labels[index + 1].start() if index + 1 < len(answer_labels) else len(text)
        if source_label.start() < answer_label.end() or source_label.start() >= next_answer:
            raise ValueError(f"Ambiguous answer/source-reference order in the PDF near {question_id}.")
        answer = normalize(text[answer_label.end():source_label.start()])
        source_reference = text[source_label.end():next_answer]
        source_reference = re.sub(
            r"QUERYA TECHNOLOGIES\s*\|\s*RAG (?:EVALUATION QUESTION BANK|BENCHMARK GROUND-TRUTH ANSWER KEY)\s*Page\s*\d+",
            " ",
            source_reference,
        )
        source_reference = re.sub(r"\bPage\s+\d+\b", " ", source_reference)
        source_reference = re.split(r"\bQ\d{3}\.\s*", source_reference, maxsplit=1)[0]
        source_reference = re.split(
            r"\s+[A-O]\.\s+(?:HR Handbook|Leave and Time-Off|Security Policy|Structured Employee|"
            r"Structured Project|Incident Log|Incident Analysis|Project Portfolio|Software Requirements|"
            r"Cross-Document|Floor Map|Change Impact)",
            source_reference,
            maxsplit=1,
        )[0]
        source_reference = re.split(
            r"Benchmark Interpretation and Scoring Notes|End of answer key", source_reference
        )[0]
        source_reference = normalize(source_reference)
        if not answer or not source_reference:
            raise ValueError(f"Missing answer or source reference for {question_id} in the PDF.")
        references[question_id] = {
            "ground_truth": answer,
            "source_reference": source_reference,
        }
    return references


def _extract_pdf_benchmark_questions(path: Path) -> list[dict[str, Any]]:
    """Extract the question text and category labels from the canonical PDF."""
    try:
        from pypdf import PdfReader
    except ModuleNotFoundError as exc:  # pragma: no cover - dependency is part of app runtime
        if exc.name != "pypdf":
            raise
        raise RuntimeError(
            "The backend Python environment is missing pypdf. Install the backend "
            "requirements into the interpreter used to start the API."
        ) from exc
    except ImportError as exc:  # pragma: no cover - dependency is part of app runtime
        raise RuntimeError(
            f"pypdf could not be imported by the backend Python environment: {exc}"
        ) from exc

    reader = PdfReader(str(path))
    if not reader.pages:
        raise ValueError(f"Evaluation question PDF is empty: {path}")
    pages = [page.extract_text() or "" for page in reader.pages]

    distribution_line = re.compile(
        r"^\s*([A-O])\.\s+(.+?)\s+[^\w\s]?\s*20 questions\s*$"
    )
    categories: dict[str, str] = {}
    for line in pages[0].splitlines():
        match = distribution_line.match(line)
        if match:
            categories[match.group(1)] = match.group(2).strip()
    if len(categories) != 15:
        raise ValueError(
            f"Expected 15 categories in the PDF distribution page; found {len(categories)}."
        )

    def normalize(value: str) -> str:
        return re.sub(r"\s+", " ", value or "").strip()

    category_by_letter = {letter: normalize(name) for letter, name in categories.items()}
    question_marker = re.compile(r"(?m)^\s*Q(\d{3})\.\s*")
    heading_marker = re.compile(r"(?m)^\s*([A-O])\.\s+([^\n]+?)\s*$")
    questions: list[dict[str, Any]] = []
    current_category: str | None = None

    for page_number, page_text in enumerate(pages[1:], start=2):
        question_matches = list(question_marker.finditer(page_text))
        heading_matches = []
        for match in heading_marker.finditer(page_text):
            letter, title = match.group(1), normalize(match.group(2))
            if letter in category_by_letter and title == category_by_letter[letter]:
                heading_matches.append((match.start(), letter))

        events: list[tuple[int, str, Any]] = [
            (position, "category", letter) for position, letter in heading_matches
        ]
        events.extend((match.start(), "question", match) for match in question_matches)
        events.sort(key=lambda event: event[0])
        active_category = current_category
        ordered_questions = [event[2] for event in events if event[1] == "question"]

        for event_index, (position, event_type, value) in enumerate(events):
            if event_type == "category":
                active_category = category_by_letter[value]
                continue

            marker = value
            question_id = f"Q{marker.group(1)}"
            next_question_position = next(
                (candidate.start() for candidate in ordered_questions
                 if candidate.start() > marker.start()),
                len(page_text),
            )
            next_heading_position = next(
                (heading_position for heading_position, _ in heading_matches
                 if heading_position > marker.end()),
                len(page_text),
            )
            end = min(next_question_position, next_heading_position)
            question_text = page_text[marker.end():end]
            question_text = re.sub(
                r"(?m)^\s*QUERYA TECHNOLOGIES\s*\|\s*RAG EVALUATION QUESTION BANK.*$",
                " ", question_text,
            )
            question_text = re.sub(r"(?m)^\s*END OF QUESTION SET.*$", " ", question_text)
            question_text = normalize(question_text)
            if not active_category:
                raise ValueError(f"Question {question_id} has no PDF category on page {page_number}.")
            if not question_text:
                raise ValueError(f"Question {question_id} has no extractable text on page {page_number}.")
            questions.append({
                "id": question_id,
                "category": active_category,
                "question": question_text,
                "ground_truth": None,
                "expected_sources": [],
                "difficulty": "medium",
            })

        if heading_matches:
            current_category = category_by_letter[heading_matches[-1][1]]
        elif events:
            current_category = active_category

    expected_ids = [f"Q{number:03d}" for number in range(1, 301)]
    actual_ids = [item["id"] for item in questions]
    if actual_ids != expected_ids:
        raise ValueError(
            "The evaluation PDF must contain exactly Q001 through Q300 in order; "
            f"found {len(actual_ids)} IDs."
        )
    counts: dict[str, int] = {}
    for item in questions:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    if len(counts) != 15 or any(count != 20 for count in counts.values()):
        raise ValueError(f"Expected 15 PDF categories with 20 questions each; found {counts}.")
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

    def benchmark_provenance(self) -> dict[str, Any]:
        """Return a stable dataset fingerprint and non-secret model settings."""
        dataset_sha256 = hashlib.sha256(self.dataset_path.read_bytes()).hexdigest()
        provenance = {
            "dataset_sha256": dataset_sha256,
            "model_configuration": {
                "llm_provider": settings.llm_provider,
                "generation_model": settings.generation_model,
                "embedding_provider": settings.embedding_provider,
                "embedding_model": settings.embedding_model,
                "reranker_model": settings.reranker_model,
                "reranking_enabled": settings.reranking_enabled,
            },
            "evaluation_methodology_version": EVALUATION_METHODOLOGY_VERSION,
        }
        if self.dataset_path.resolve() == DEFAULT_DATASET_PATH.resolve():
            reference_path = DEFAULT_GROUND_TRUTH_REFERENCE_PATH
            ground_truth_pdf = EVALUATION_DIR / "Querya_Ground_Truth_Answers_300.pdf"
            provenance.update({
                "reference_dataset_sha256": hashlib.sha256(reference_path.read_bytes()).hexdigest(),
                "ground_truth_pdf_sha256": hashlib.sha256(ground_truth_pdf.read_bytes()).hexdigest(),
            })
        return provenance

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

    def _read_manifest_file(self, path: Path) -> dict[str, Any] | None:
        signature = _path_signature(path)
        if signature == ("missing",):
            return None
        cache_key = str(path.resolve())
        cached = _cache_lookup(_MANIFEST_CACHE, cache_key, signature)
        if cached is not None:
            return cached
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("evaluation_run_manifest_unreadable", extra={"path": str(path)})
            return None
        _cache_store(_MANIFEST_CACHE, cache_key, signature, manifest, _MANIFEST_CACHE_LIMIT)
        return manifest

    def list_run_manifests(self) -> list[dict[str, Any]]:
        manifests = []
        for path in self.runs_dir.glob("*.json"):
            manifest = self._read_manifest_file(path)
            if manifest is not None:
                # Callers reconcile and persist top-level state; nested question
                # states stay shared so repeated dashboard reads stay cheap.
                manifests.append(dict(manifest))
        return sorted(manifests, key=lambda item: item.get("updated_at") or item.get("started_at") or "", reverse=True)

    def _benchmark_record_paths(self, run_id: str | None = None) -> list[Path]:
        if not self.benchmark_dir.exists():
            return []

        # A run manifest is the index for its own records. Reading every record
        # file for each dashboard request makes the 300-row metrics endpoint
        # increasingly slow as benchmark history grows. Keep the old scan for
        # unindexed/legacy runs and for incomplete manifests whose files are
        # missing, so historical records remain discoverable.
        record_paths: list[Path] | None = None
        if run_id:
            manifest_path = self.runs_dir / f"{run_id}.json"
            try:
                manifest = self._read_manifest_file(manifest_path)
                if manifest is None:
                    raise ValueError("manifest not found")
                record_ids = {
                    state.get("record_id")
                    for state in (manifest.get("questions") or {}).values()
                    if isinstance(state, dict) and isinstance(state.get("record_id"), str)
                }
                if record_ids and all(Path(record_id).name == record_id for record_id in record_ids):
                    indexed_paths = [self.benchmark_dir / f"{record_id}.json" for record_id in record_ids]
                    if all(path.is_file() for path in indexed_paths):
                        record_paths = indexed_paths
            except (OSError, ValueError, AttributeError):
                pass

        return record_paths if record_paths is not None else sorted(self.benchmark_dir.glob("*.json"))

    def list_benchmark_metric_records(self, run_id: str | None = None, deduplicate: bool = True) -> list[dict[str, Any]]:
        """Load only the persisted fields needed for dashboard aggregates."""
        cache_key = (str(self.benchmark_dir.resolve()), run_id, deduplicate)
        manifest_path = self.runs_dir / f"{run_id}.json" if run_id else None
        signature: tuple[Any, ...] | None = None
        if manifest_path is not None:
            signature = _path_signature(manifest_path)
            if signature != ("missing",):
                cached = _cache_lookup(_METRIC_RECORD_CACHE, cache_key, signature)
                if cached is not None:
                    return [dict(record) for record in cached]

        records: list[dict[str, Any]] = []
        for path in self._benchmark_record_paths(run_id):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if run_id is not None and data.get("benchmark_run_id") != run_id:
                    continue
                records.append({
                    "record_id": data.get("record_id"),
                    "question_id": data.get("question_id"),
                    "category": data.get("category"),
                    "status": data.get("status"),
                    "metrics": data.get("metrics") or [],
                    "latency_ms": data.get("latency_ms"),
                    "started_at": data.get("started_at") or data.get("timestamp"),
                    "completed_at": data.get("completed_at"),
                })
            except (OSError, json.JSONDecodeError):
                continue

        if deduplicate and run_id is not None:
            by_qid: dict[str, dict[str, Any]] = {}

            def _rank(record: dict[str, Any]):
                return (
                    1 if record.get("status") == "completed" else 0,
                    record.get("completed_at") or record.get("started_at") or "",
                )

            for record in sorted(records, key=_rank):
                by_qid[record.get("question_id") or record.get("record_id", "")] = record
            records = list(by_qid.values())

        records = sorted(records, key=lambda record: record.get("started_at") or "", reverse=True)
        if signature is not None and signature != ("missing",):
            _cache_store(
                _METRIC_RECORD_CACHE, cache_key, signature, records, _METRIC_RECORD_CACHE_LIMIT
            )
        return [dict(record) for record in records]

    def list_benchmark_records(self, run_id: str | None = None, deduplicate: bool = True) -> list[BenchmarkEvaluationRecord]:
        records: list[BenchmarkEvaluationRecord] = []
        paths = self._benchmark_record_paths(run_id)
        for path in paths:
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
        signature = _directory_signature(self.live_dir)
        cache_key = str(self.live_dir.resolve())
        cached = _cache_lookup(_LIVE_RECORD_CACHE, cache_key, signature)
        if cached is not None:
            return [record.model_copy() for record in cached]

        records: list[LiveEvaluationRecord] = []
        if not self.live_dir.exists():
            return records
        for path in sorted(self.live_dir.glob("*.json")):
            try:
                records.append(LiveEvaluationRecord.model_validate_json(path.read_text(encoding="utf-8")))
            except Exception:
                logger.exception("LIVE_EVAL_RECORD_READ_FAILED", extra={"path": str(path)})
        records = sorted(records, key=lambda r: r.started_at or r.timestamp, reverse=True)[:LIVE_HISTORY_LIMIT]
        _cache_store(_LIVE_RECORD_CACHE, cache_key, signature, records, _LIVE_RECORD_CACHE_LIMIT)
        return [record.model_copy() for record in records]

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
        provenance = self.benchmark_provenance()
        provider_used = raw.get("provider_used") if isinstance(raw, Mapping) else None
        if provider_used:
            provenance["model_configuration"] = {
                **(provenance.get("model_configuration") or {}),
                "answer_provider": provider_used,
            }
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
            source_reference=item.source_reference,
            cache_status=artifacts["cache_status"],
            benchmark_run_id=benchmark_run_id,
            started_at=started_at,
            completed_at=_utc_timestamp(),
            timings=timings,
            **provenance,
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
            answer_provider=artifact.answer_provider,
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
            answer_provider=artifact.answer_provider,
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

    def build_run_summary(
        self,
        manifest: Mapping[str, Any],
        records: Sequence[Mapping[str, Any] | Any] | None = None,
        questions: Sequence[BenchmarkQuestion] | None = None,
    ) -> dict[str, Any]:
        """Derive the durable summary stored on a benchmark run manifest.

        Values come only from persisted record fields and manifest question
        states. Metric averages reuse ``aggregate_metric_results`` unchanged.
        """
        run_id = manifest.get("run_id")

        def _field(record: Any, name: str) -> Any:
            if isinstance(record, Mapping):
                return record.get(name)
            return getattr(record, name, None)

        if records is None:
            records = self.list_benchmark_metric_records(run_id=run_id, deduplicate=True) if run_id else []
        if questions is None:
            questions = self.load_benchmark_questions()

        states = [state for state in (manifest.get("questions") or {}).values() if isinstance(state, Mapping)]
        counts = {
            name: sum(1 for state in states if state.get("status") == name)
            for name in ("completed", "failed", "timeout", "not_answerable", "running", "pending")
        }
        total = int(manifest.get("total") or len(states))
        completed_records = [record for record in records if _field(record, "status") == "completed"]
        latencies = sorted(
            float(latency)
            for latency in (_field(record, "latency_ms") for record in completed_records)
            if latency is not None
        )
        aggregate = aggregate_metric_results(records)
        approved_statuses = {"verified", "human_approved"}
        not_answerable_statuses = {"not_answerable", "not_answerable_from_kb", "unanswerable"}
        dataset_sha256 = manifest.get("dataset_sha256")
        return {
            "run_id": run_id,
            "status": manifest.get("status"),
            "started_at": manifest.get("started_at"),
            "completed_at": manifest.get("completed_at"),
            "updated_at": manifest.get("updated_at"),
            "dataset_name": manifest.get("dataset_name") or self.dataset_path.name,
            "dataset_sha256": dataset_sha256,
            "total_questions": total,
            "completed": counts["completed"],
            "failed": counts["failed"],
            "timeout": counts["timeout"],
            "not_answerable": counts["not_answerable"],
            "running": counts["running"],
            "pending": counts["pending"],
            "skipped": manifest.get("skipped", 0),
            "record_count": len(records),
            "evaluated_records": len(completed_records),
            "with_reference": sum(1 for question in questions if has_usable_ground_truth(question.ground_truth)),
            "human_approved": sum(
                1 for question in questions
                if (question.ground_truth_status or "").casefold() in approved_statuses
            ),
            "not_answerable_questions": sum(
                1 for question in questions
                if (question.ground_truth_status or "").casefold() in not_answerable_statuses
            ),
            "metrics": aggregate["metrics"],
            "average_response_latency_ms": aggregate.get("average_response_latency"),
            "median_response_latency_ms": (
                (latencies[len(latencies) // 2] if len(latencies) % 2 else
                 (latencies[len(latencies) // 2 - 1] + latencies[len(latencies) // 2]) / 2)
                if latencies else None
            ),
            "error": manifest.get("error"),
            "effective_concurrency": manifest.get("effective_concurrency"),
            "performance": manifest.get("performance"),
            "generated_at": _utc_timestamp(),
        }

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
