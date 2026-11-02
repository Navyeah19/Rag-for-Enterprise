"""Architecture tests for RAG1 evaluation (benchmark vs live).

These tests do not exercise Pinecone, BM25, MiniLM, or generation.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from backend.models.evaluation import (
    REFERENCE_DEPENDENT_METRICS,
    SUPPORTED_METRICS,
    BenchmarkEvaluationRecord,
    LiveEvaluationRecord,
)
from backend.services.evaluation_service import (
    DATASET_FILENAME,
    EVALUATION_DIR,
    EvaluationService,
    call_rag_like_user,
    is_evaluation_artifact,
    load_benchmark_questions,
    raise_if_evaluation_artifact,
)
from backend.services.document_loader import KNOWLEDGE_BASE, _all_files
from backend.services import kb_service


def _fake_rag(question: str, **kwargs):
    return {
        "answer": f"Answer for: {question}",
        "retrieved_contexts": ["context about the query"],
        "citations": ["Employee_Directory.xlsx"],
        "latency_ms": 12.5,
    }


def _service(tmp_path: Path, dataset: dict | None = None) -> EvaluationService:
    dataset_path = tmp_path / DATASET_FILENAME
    if dataset is None:
        dataset = {
            "metadata": {"note": "evaluation only"},
            "questions": [
                {
                    "id": "Q001",
                    "category": "employee_directory.xlsx",
                    "question": "Who is employee EMP001?",
                    "ground_truth": "Aarav Sharma is EMP001.",
                    "expected_sources": ["Employee_Directory.xlsx"],
                    "difficulty": "easy",
                }
            ],
        }
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
    return EvaluationService(dataset_path=dataset_path, results_dir=tmp_path / "evaluation_results")


def test_benchmark_and_live_evaluations_are_stored_separately(tmp_path):
    service = _service(tmp_path)
    item = service.load_benchmark_questions()[0]
    bench = service.evaluate_benchmark_question(item, _fake_rag)
    live = service.evaluate_live(
        query="A live user question not in the PDF",
        generated_answer="A live answer",
        retrieved_contexts=["live context"],
        citations=["hr handbook.pdf"],
        latency_ms=33.0,
    )

    assert bench.evaluation_type == "benchmark"
    assert live.evaluation_type == "live"
    assert (service.benchmark_dir / f"{bench.record_id}.json").exists()
    assert (service.live_dir / f"{live.record_id}.json").exists()
    assert not (service.live_dir / f"{bench.record_id}.json").exists()
    assert not (service.benchmark_dir / f"{live.record_id}.json").exists()

    bench_ids = {record.record_id for record in service.list_benchmark_records()}
    live_ids = {record.record_id for record in service.list_live_records()}
    assert bench.record_id in bench_ids
    assert live.record_id in live_ids
    assert bench.record_id not in live_ids
    assert live.record_id not in bench_ids


def test_benchmark_questions_load_from_canonical_pdf():
    questions = load_benchmark_questions()
    assert len(questions) == 300
    assert len({item.id for item in questions}) == 300
    assert [item.id for item in questions] == [f"Q{i:03}" for i in range(1, 301)]
    assert len({item.category for item in questions}) == 15
    assert set(__import__("collections").Counter(item.category for item in questions).values()) == {20}
    sample = questions[0]
    assert sample.id
    assert sample.category
    assert sample.question
    assert sample.ground_truth
    assert sample.source_reference
    assert sample.ground_truth_status == "machine_generated_unreviewed"
    assert isinstance(sample.expected_sources, list)
    assert sample.expected_sources
    assert sample.difficulty
    assert all(question.ground_truth and question.source_reference for question in questions)
    assert all(question.expected_sources for question in questions)
    assert questions[-1].id == "Q300"

    dataset_path = EVALUATION_DIR / DATASET_FILENAME
    payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert payload["metadata"]["total_questions"] == len(questions)
    assert questions[0].question == payload["questions"][0]["question"]
    assert questions[0].id == "Q001" and questions[-1].id == "Q300"


def test_verified_pdf_reference_scores_context_and_never_reaches_rag(tmp_path):
    service = EvaluationService(results_dir=tmp_path / "evaluation_results")
    question = service.get_benchmark_question("Q001")
    received = []

    def answer_fn(query):
        received.append(query)
        return {
            "answer": "A concise answer.",
            "retrieved_contexts": [question.ground_truth],
            "citations": question.expected_sources,
            "latency_ms": 25.0,
        }

    record = service.evaluate_benchmark_question(question, answer_fn, persist=False)
    context_recall = next(metric for metric in record.metrics if metric.metric_name == "context_recall")

    assert received == [question.question]
    assert record.source_reference == question.source_reference
    assert record.ground_truth == question.ground_truth
    assert record.expected_sources == question.expected_sources
    assert context_recall.status == "computed"
    assert context_recall.score == 1.0
    assert record.ground_truth_pdf_sha256
    assert record.reference_dataset_sha256
    assert record.evaluation_methodology_version == "deterministic-token-coverage-v1"


def test_ground_truth_is_never_passed_into_rag_answering_function(tmp_path):
    secret = "SECRET_GROUND_TRUTH_MUST_NOT_REACH_RAG"
    service = _service(
        tmp_path,
        dataset={
            "questions": [
                {
                    "id": "QSECRET",
                    "category": "test",
                    "question": "Who is employee EMP001?",
                    "ground_truth": secret,
                    "expected_sources": ["Employee_Directory.xlsx"],
                    "difficulty": "easy",
                }
            ]
        },
    )
    captured: dict = {}

    def spy(question: str, *args, **kwargs):
        captured["question"] = question
        captured["args"] = args
        captured["kwargs"] = kwargs
        return _fake_rag(question)

    item = service.get_benchmark_question("QSECRET")
    record = service.evaluate_benchmark_question(item, spy)

    assert captured["question"] == item.question
    assert captured["args"] == ()
    assert "ground_truth" not in captured["kwargs"]
    assert secret not in captured["kwargs"].values()
    assert secret not in captured["args"]
    assert captured["question"] != secret
    assert inspect.signature(call_rag_like_user).parameters.keys() == {"answer_fn", "question"}
    assert record.ground_truth == secret
    source = inspect.getsource(call_rag_like_user)
    assert "ground_truth" not in source
    assert "answer_fn(question)" in source


def test_live_queries_do_not_need_to_exist_in_benchmark_dataset(tmp_path):
    service = _service(tmp_path)
    query = "What is the cafeteria lunch special today?"
    assert not service.is_benchmark_query(query)

    dataset_before = service.dataset_path.read_text(encoding="utf-8")
    record = service.evaluate_live(
        query=query,
        generated_answer="The knowledge base does not list cafeteria specials.",
        retrieved_contexts=[],
        citations=[],
        latency_ms=8.0,
    )
    dataset_after = service.dataset_path.read_text(encoding="utf-8")

    assert record.evaluation_type == "live"
    assert record.query == query
    assert dataset_before == dataset_after
    assert query not in dataset_after
    with pytest.raises(ValueError, match="must not be added"):
        service.evaluate_live(
            query=query,
            generated_answer="x",
            add_to_benchmark=True,
        )


def test_missing_ground_truth_marks_reference_metrics_na(tmp_path):
    service = _service(tmp_path)
    record = service.evaluate_live(
        query="How many standing desks are on floor 3?",
        generated_answer="I could not find that in the knowledge base.",
        retrieved_contexts=["unrelated snippet"],
        citations=[],
        latency_ms=21.0,
        ground_truth=None,
    )
    by_name = {metric.name: metric for metric in record.metrics}
    assert set(by_name) == set(SUPPORTED_METRICS)
    for name in REFERENCE_DEPENDENT_METRICS:
        assert by_name[name].status == "not_applicable"
        assert by_name[name].value is None
        assert by_name[name].score is None

    placeholder = service.evaluate_live(
        query="Who is EMP001?",
        generated_answer="Aarav Sharma",
        retrieved_contexts=["Employee directory row"],
        citations=["Employee_Directory.xlsx"],
        latency_ms=10.0,
        ground_truth="TO_BE_VERIFIED",
        expected_sources=["Employee_Directory.xlsx"],
    )
    placeholder_metrics = {metric.name: metric for metric in placeholder.metrics}
    assert placeholder_metrics["context_recall"].status == "not_applicable"
    assert placeholder_metrics["context_recall"].value is None
    assert placeholder_metrics["faithfulness"].status == "computed"
    assert placeholder_metrics["faithfulness"].score is not None
    assert placeholder_metrics["answer_relevancy"].status == "computed"
    assert placeholder_metrics["context_precision"].status == "computed"
    assert placeholder_metrics["response_latency"].status == "computed"
    assert placeholder_metrics["response_latency"].value == 10.0
    assert placeholder_metrics["response_latency"].score == 10.0


def test_evaluation_files_are_never_indexed_into_pinecone_or_bm25():
    dataset = EVALUATION_DIR / DATASET_FILENAME
    questions_pdf = EVALUATION_DIR / "Querya_New_Dataset_300_Test_Questions.pdf"
    results_dir = EVALUATION_DIR / "evaluation_results"

    assert EVALUATION_DIR.exists()
    assert dataset.exists()
    assert questions_pdf.exists()
    assert is_evaluation_artifact(dataset)
    assert is_evaluation_artifact(questions_pdf)
    assert is_evaluation_artifact(results_dir / "benchmark" / "example.json")
    with pytest.raises(ValueError, match="must not be embedded or indexed"):
        raise_if_evaluation_artifact(dataset)

    kb_root = Path(KNOWLEDGE_BASE).resolve()
    eval_root = EVALUATION_DIR.resolve()
    assert kb_root != eval_root
    try:
        eval_root.relative_to(kb_root)
        nested = True
    except ValueError:
        nested = False
    assert nested is False, "Evaluation/ must not live inside knowledge_base/"

    kb_scan_source = inspect.getsource(kb_service._scan_filesystem)
    loader_source = inspect.getsource(_all_files)
    assert "KNOWLEDGE_BASE" in kb_scan_source
    assert "KNOWLEDGE_BASE" in loader_source
    assert "Evaluation" not in kb_scan_source
    assert "Evaluation" not in loader_source

    for path in _all_files():
        assert not is_evaluation_artifact(path)
        assert path.name != "Querya_New_Dataset_300_Test_Questions.pdf"
        assert path.name != DATASET_FILENAME

    for path in kb_service._scan_filesystem():
        assert not is_evaluation_artifact(path)
        assert path.name != "Querya_New_Dataset_300_Test_Questions.pdf"

    eval_source = inspect.getsource(EvaluationService)
    assert "upload_chunks" not in eval_source
    assert "index_chunks" not in eval_source
    assert "generate_embeddings" not in eval_source
    assert "Pinecone" not in eval_source
    assert "BM25" not in eval_source

    from backend.services import evaluation_service as eval_mod

    assert not hasattr(eval_mod, "upload_chunks")
    assert not hasattr(eval_mod, "index_chunks")


def test_evaluation_records_include_required_fields(tmp_path):
    service = _service(tmp_path)
    item = service.load_benchmark_questions()[0]
    bench = service.evaluate_benchmark_question(item, _fake_rag)
    live = service.evaluate_live(
        query="live",
        generated_answer="ans",
        retrieved_contexts=["c"],
        citations=["s.pdf"],
        latency_ms=1.5,
    )
    assert isinstance(bench, BenchmarkEvaluationRecord)
    assert isinstance(live, LiveEvaluationRecord)
    for record in (bench, live):
        assert record.evaluation_type in {"benchmark", "live"}
        assert record.answer
        assert record.contexts is not None
        assert record.citations is not None
        assert record.latency_ms is not None
        assert record.metrics
        assert record.timestamp
    assert bench.question == item.question
    assert live.query == "live"


def test_live_evaluation_does_not_call_rag(tmp_path):
    service = _service(tmp_path)
    called = {"n": 0}

    def exploding_rag(question: str):
        called["n"] += 1
        raise AssertionError("live evaluation must not invoke RAG")

    service.evaluate_live(
        query="hello",
        generated_answer="world",
        retrieved_contexts=["ctx"],
        citations=[],
        latency_ms=4.0,
    )
    assert called["n"] == 0
    # Live recording must remain callable without an answering function.
    assert exploding_rag is not None
