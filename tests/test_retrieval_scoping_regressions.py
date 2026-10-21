"""Regressions for retrieval scoping, evaluation aggregation, and generation recovery.

Each test guards a measured benchmark defect: a question about one record
retrieving a whole table, a prose question receiving an entire table's rows,
aggregates blending several runs, an abandoned retrieval call holding the
request thread, and a context overflow answering with an outage message.
"""

import dataclasses
import time

import pytest

from backend.config import settings
from backend.models.evaluation import BenchmarkEvaluationRecord, EvaluationMetricResult
from backend.services import chat_service
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import _trim_context_for_retry, _verified_single_record_join_answer, generate_answer
from backend.services.evaluation_service import EvaluationService
from backend.services.hybrid_search import HybridSearchService, _structured_table_marker
from backend.services.retrieval_models import CROSS_TABLE_RECORD_SET_MARKER, SINGLE_RECORD_JOIN_MARKER
from backend.services.structured_query_detector import detect_structured_intent
from backend.services.providers.base import ProviderError, ProviderErrorCode


class _FakeReranker:
    """Ranks by length so the fixture stays deterministic without a model."""

    def predict(self, pairs):
        return [min(len(document), 50) for _, document in pairs]


def _chunk(chunk_id, text, doc_type, sid, filename, headers, row=None):
    metadata = {
        "doc_type": doc_type,
        "structured_id": sid,
        "headers": headers,
        "document_title": filename.split(".")[0].capitalize(),
        "sheet": "Sheet1",
        "filename": filename,
        "path": filename,
    }
    if row is not None:
        metadata["row"] = row
    return {"id": chunk_id, "text": text, "filename": filename, "path": filename, "metadata": metadata}


def _directory_corpus(row_count=30):
    """One employee directory plus one allocation table, both schema-anchored."""
    dir_headers = ["employee_id", "employee_name", "department", "reporting_manager"]
    alloc_headers = ["employee_id", "project_id", "project_name", "project_role"]
    chunks = [
        _chunk("dir-schema", "Employee Directory\nColumns\n" + "\n".join(dir_headers),
               "table_schema", "sid-dir", "directory.csv", dir_headers),
        _chunk("alloc-schema", "Project Allocation\nColumns\n" + "\n".join(alloc_headers),
               "table_schema", "sid-alloc", "allocations.csv", alloc_headers),
    ]
    for index in range(1, row_count + 1):
        employee = f"EMP{index:03d}"
        chunks.append(_chunk(
            f"dir-{employee}",
            f"This record comes from the Employee Directory.\n"
            f"Employee ID: {employee}\nEmployee Name: Person {index}\n"
            f"Department: {'Facilities' if index % 5 == 0 else 'Software Engineering'}\n"
            f"Reporting Manager: MGR{index % 7}",
            "table_row", "sid-dir", "directory.csv", dir_headers, row=index + 1,
        ))
        chunks.append(_chunk(
            f"alloc-{employee}",
            f"This record comes from the Project Allocation.\n"
            f"Employee ID: {employee}\nProject ID: PRJ{index % 4}\n"
            f"Project Name: Project {chr(65 + index % 4)}\nProject Role: Engineer {index}",
            "table_row", "sid-alloc", "allocations.csv", alloc_headers, row=index + 1,
        ))
    return chunks


def _service(tmp_path, chunks):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", chunks)
    return service


def _rows(result):
    return [c for c in result.chunks if c.metadata.get("doc_type") == "table_row"]


# ── Employee-ID resolution and roster scoping ────────────────────────────────

def test_single_record_lookup_returns_the_named_record_only(tmp_path):
    """'What project is EMP003 assigned to?' must not read the whole portfolio."""
    service = _service(tmp_path, _directory_corpus())

    result = service.retrieve("What project is EMP003 assigned to?", use_semantic=False)

    text = "\n".join(chunk.text for chunk in result.chunks)
    assert "EMP003" in text
    assert "Person 3" in text, "the joined employee record must stay reachable"
    assert "PRJ3" in text
    foreign = [c for c in _rows(result) if "EMP003" not in c.text and "MGR3" not in c.text]
    assert not foreign, f"records other than the named one leaked into context: {[c.id for c in foreign]}"


def test_plural_question_with_an_identifier_keeps_the_related_set(tmp_path):
    """'Which employees report to MGR1?' asks for a set, not MGR1's own row."""
    service = _service(tmp_path, _directory_corpus())

    result = service.retrieve("Which employees report to MGR1?", use_semantic=False)

    text = "\n".join(chunk.text for chunk in result.chunks)
    assert "Reporting Manager: MGR1" in text
    matched = [c for c in _rows(result) if "Reporting Manager: MGR1" in c.text]
    assert len(matched) >= 1


def test_a_row_labels_a_value_with_its_column_name(tmp_path):
    """A record stays readable when its text label and header differ by separator.

    The row prints "Employee ID: EMP003" while the schema holds "employee_id".
    Reading the value only when the two match character for character left the
    record with no fields at all, so an identifier the row plainly stated was
    reported as absent from the indexed records.
    """
    from backend.services import entity_grounding

    service = _service(tmp_path, _directory_corpus())
    entity_grounding.clear_relational_store_cache()
    store = entity_grounding.get_relational_store(
        BM25CorpusCache(str(tmp_path / "bm25.json")), "enterprise"
    )

    directory = next(table for table in store.tables().values() if "reporting_manager" in table["headers"])
    values = directory["rows"][0]["values"]
    assert values["employeeid"] == "EMP001", values
    assert values["reportingmanager"] == "MGR1", values
    assert all(entry["values"] for entry in directory["rows"]), "a record read back with no fields"


def test_equivalent_report_to_phrasings_return_the_same_rows(tmp_path):
    """Two wordings of one relationship are one query, not two engines.

    "Which employees report to MGR1?" and "Who reports to MGR1?" state the same
    filter over the same column. The measured defect was the second reading the
    stated code as the record being asked about and answering with the whole
    table, so the expected rows are computed from the fixture's own column.
    """
    manager = "MGR1"
    expected = {
        f"EMP{index:03d}"
        for index in range(1, 31)
        if index % 7 == int(manager[len("MGR"):])
    }
    service = _service(tmp_path, _directory_corpus())

    results = {
        question: service.retrieve(question, use_semantic=False)
        for question in (f"Which employees report to {manager}?", f"Who reports to {manager}?")
    }

    employees_by_question = {}
    for question, result in results.items():
        text = "\n".join(chunk.text for chunk in result.chunks)
        named = {employee for employee in expected if employee in text}
        assert named == expected, f"{question} kept {sorted(named)}"
        assert "MGR2" not in text.replace(manager, ""), f"{question} leaked another manager's rows"
        employees_by_question[question] = named
        assert result.citations == ["directory.csv"], result.citations

    assert len({frozenset(v) for v in employees_by_question.values()}) == 1


def test_prose_question_does_not_receive_a_whole_table(tmp_path):
    """A how-does-it-work question that mentions a column word is not a record set."""
    assert detect_structured_intent(
        "How are reporting relationships between employees determined?"
    ).operation == "none"
    service = _service(tmp_path, _directory_corpus(row_count=30))

    result = service.retrieve("How are reporting relationships between employees determined?", use_semantic=False)

    # Two tables in the corpus; expansion may carry at most the scored candidate
    # window for each, never all sixty rows.
    assert len(_rows(result)) <= 2 * settings.rerank_candidate_limit


def test_record_set_question_still_expands_completely(tmp_path):
    """The bound above must not truncate a question that does ask for the set."""
    service = _service(tmp_path, _directory_corpus(row_count=25))

    result = service.retrieve("list all employees in the directory", use_semantic=False)

    directory_rows = [c for c in _rows(result) if c.metadata.get("structured_id") == "sid-dir"]
    assert len(directory_rows) == 25


# ── Citation provenance for joined records ───────────────────────────────────

def test_joined_lookup_keeps_every_contributing_source_cited(tmp_path):
    """Rendering one joined record must not erase the sources it was built from."""
    service = _service(tmp_path, _directory_corpus())

    result = service.retrieve("What project is EMP003 assigned to?", use_semantic=False)

    assert {"directory.csv", "allocations.csv"} <= set(result.citations)
    files = {detail.get("filename") for detail in result.citation_details}
    assert {"directory.csv", "allocations.csv"} <= files
    for detail in result.citation_details:
        if detail.get("doc_type") == "table_row":
            assert "EMP003" in detail["chunk_text"]


# ── Retrieval timeout must not hold the request thread ────────────────────────

def test_semantic_timeout_does_not_wait_for_the_abandoned_call(tmp_path, monkeypatch):
    import dataclasses

    from backend.services import hybrid_search as hybrid_module

    service = _service(tmp_path, _directory_corpus(row_count=3))
    monkeypatch.setattr(
        hybrid_module,
        "settings",
        dataclasses.replace(settings, retrieval_timeout_seconds=0.2),
    )

    def slow_semantic(*args, **kwargs):
        time.sleep(2.0)
        return []

    monkeypatch.setattr(service, "_semantic_search", slow_semantic)

    started = time.monotonic()
    result = service.retrieve("employee directory", use_semantic=True)
    elapsed = time.monotonic() - started

    assert elapsed < 1.5, f"timed-out retrieval still blocked for {elapsed:.1f}s"
    assert result.citations, "the keyword path must still answer when semantics time out"


# ── Context-overflow recovery ─────────────────────────────────────────────────

def _evidence_context(sources=3, characters=400):
    blocks = []
    for source in range(1, sources + 1):
        items = [
            f"  EVIDENCE {item}\n"
            f"    location: p{source}i{item}\n"
            f"    text: {'fact ' + str(source) + str(item) * 6}"
            for item in range(1, 5)
        ]
        blocks.append(f"SOURCE: doc{source}.pdf\n" + "\n".join(items))
    context = "\n\n".join(blocks)
    return context * max(1, characters // max(1, len(context)))


def test_trim_context_for_retry_drops_whole_evidence_items():
    context = _evidence_context()

    trimmed = _trim_context_for_retry(context)

    assert trimmed
    assert len(trimmed) < len(context)
    assert not trimmed.endswith(" "), "trimming should land on a boundary, not mid-item"
    for line in trimmed.splitlines():
        if line.strip():
            assert not line.startswith("text: fa"), "an evidence item was cut in half"


def test_trim_context_for_retry_refuses_when_nothing_can_be_dropped():
    single = "SOURCE: only.pdf\n  EVIDENCE 1\n    text: the entire evidence is one item"

    assert _trim_context_for_retry(single) == ""


def test_generate_answer_retries_with_a_smaller_prompt_after_overflow(monkeypatch):
    from backend.services import chat_service

    prompts = []

    def flaky_generate_text(prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            raise ProviderError(
                "Ollama context overflow: request exceeds context length",
                code=ProviderErrorCode.CONTEXT_TOO_LARGE,
                retryable=False,
            )
        return "The documented procedure is reviewed each quarter."

    monkeypatch.setattr(chat_service, "generate_text", flaky_generate_text)
    context = _evidence_context(sources=4, characters=4000)

    answer = generate_answer("How often is the vendor review cycle documented?", context)

    assert answer.startswith("The documented procedure")
    assert len(prompts) == 2
    assert len(prompts[1]) < len(prompts[0]), "the retry must send a smaller prompt"


def test_other_provider_failures_are_not_retried_with_a_cut_context(monkeypatch):
    from backend.services import chat_service

    prompts = []

    def unavailable_generate_text(prompt):
        prompts.append(prompt)
        raise ProviderError(
            "Ollama error: connection refused",
            code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
            retryable=False,
        )

    monkeypatch.setattr(chat_service, "generate_text", unavailable_generate_text)

    answer = generate_answer("How often is the review cycle documented?", _evidence_context(characters=4000))

    assert len(prompts) == 1, "an outage is not a prompt-size problem"
    assert answer == settings.llm_error_message


# ── Per-source attribution for a joined single-record lookup ─────────────────

_JOINED_LOOKUP_CONTEXT = f"""SOURCE: incident_log.csv
  source_file: incident_log.csv
  EVIDENCE 1
    requirement: structured
    location: Sheet incident_log
    sheet_name: incident_log
    evidence:
      {SINGLE_RECORD_JOIN_MARKER}:
      ### Incident Log

      | Incident ID | Employee ID | Assigned Team | Status | Project Name | Employee Name |
      |---|---|---|---|---|---|
      | INC001 | EMP034 | Cyber Security | Resolved | Atlas | Aarav Sharma |

      [JOINED STRUCTURED RECORDS - joined on incidentid]
      - Incident ID: INC001
          Incident ID: INC001
          Employee ID: EMP034
          Assigned Team: Cyber Security
          Status: Resolved (from incident_log.csv)
          Project Name: Atlas (from project_allocation.xlsx)
          Employee Name: Aarav Sharma (from Employee_Directory.xlsx)

SOURCE: project_allocation.xlsx
  source_file: project_allocation.xlsx
  EVIDENCE 1
    requirement: structured
    evidence:
      Employee ID: EMP034
      Project Name: Atlas
"""


def test_single_record_lookup_answers_the_asked_field_with_its_own_source():
    """A merged row states no source, so each field is attributed separately."""
    answer = _verified_single_record_join_answer("Which team handled INC001?", _JOINED_LOOKUP_CONTEXT)
    assert answer == "The Assigned Team for INC001 is Cyber Security (incident_log.csv)."


def test_joined_lookup_does_not_restate_columns_the_question_did_not_ask():
    """Every joined column printed is a claim the cited file does not make."""
    answer = _verified_single_record_join_answer("Which team handled INC001?", _JOINED_LOOKUP_CONTEXT)
    assert "|" not in answer
    for value in ("Atlas", "Aarav Sharma", "EMP034"):
        assert value not in answer


_RECORD_SET_CONTEXT = f"""SOURCE: Employee_Directory.xlsx
  source_file: Employee_Directory.xlsx
  EVIDENCE 1
    requirement: structured
    evidence:
      {CROSS_TABLE_RECORD_SET_MARKER}:
      ### Employee Directory

      | Employee ID | Employee Name | Department | Project Role |
      |---|---|---|---|
      | EMP001 | Aarav Sharma | AI Engineering | VP |
      | EMP002 | Ananya Reddy | AI Engineering | Senior AI Engineer |
      | EMP003 | Bhav Patel | Cloud Engineering | DevOps Engineer |

      [JOINED STRUCTURED RECORDS - joined on employeeid]
      - Employee ID: EMP001
          Employee Name: Aarav Sharma
"""


def test_open_question_about_one_record_leaves_the_table_in_charge():
    """No column matches the question's own words, so nothing is invented."""
    assert _verified_single_record_join_answer("What risk does INC001 expose?", _JOINED_LOOKUP_CONTEXT) is None


def test_record_set_table_is_never_narrowed_to_one_field():
    """Attribution must not trim the evidence a roster question needs."""
    assert _verified_single_record_join_answer("list all employees", _RECORD_SET_CONTEXT) is None

    answer = generate_answer("list all employees in the directory", _RECORD_SET_CONTEXT)

    for employee in ("EMP001", "EMP002", "EMP003"):
        assert employee in answer, f"roster row {employee} was dropped from the answer"


def test_lookup_answer_is_verified_evidence_not_a_generated_restatement(monkeypatch):
    """The value and its source both come from the record, so the model is not asked."""

    def never_generate(prompt):
        raise AssertionError("a verified single-record field must not be sent to the model")

    monkeypatch.setattr(chat_service, "generate_text", never_generate)

    answer = generate_answer("Which team handled INC001?", _JOINED_LOOKUP_CONTEXT)

    assert answer == "The Assigned Team for INC001 is Cyber Security (incident_log.csv)."


@pytest.mark.parametrize(
    "lookup_ids,has_joins,expected",
    [
        ({"inc001"}, True, SINGLE_RECORD_JOIN_MARKER),
        ({"inc001"}, False, CROSS_TABLE_RECORD_SET_MARKER),
        (set(), True, CROSS_TABLE_RECORD_SET_MARKER),
        (None, True, CROSS_TABLE_RECORD_SET_MARKER),
    ],
)
def test_only_an_identifier_scoped_join_switches_the_table_marker(lookup_ids, has_joins, expected):
    """A record set keeps the legacy marker; a scoped join names each field's source."""
    assert _structured_table_marker(lookup_ids, has_joins) == expected


# ── Benchmark aggregation over one identifiable run ───────────────────────────
def _eval_service(tmp_path):
    service = EvaluationService(results_dir=tmp_path / "results")
    service.benchmark_dir.mkdir(parents=True, exist_ok=True)
    service.runs_dir.mkdir(parents=True, exist_ok=True)
    return service


def _metric(name, score, status="computed"):
    return EvaluationMetricResult(
        metric_name=name,
        name=name,
        score=score,
        status=status,
        explanation="fixture",
    )


def _record(record_id, run_id, question_id, score):
    return BenchmarkEvaluationRecord(
        evaluation_type="benchmark",
        record_id=record_id,
        benchmark_run_id=run_id,
        question_id=question_id,
        category="test",
        question=f"question {question_id}",
        answer="answer",
        contexts=["context"],
        citations=["doc.pdf"],
        latency_ms=100.0,
        timestamp="2026-10-01T00:00:00Z",
        status="completed",
        metrics=[_metric("faithfulness", score)],
    )


def _eval_service(tmp_path):
    service = EvaluationService(results_dir=tmp_path / "results")
    for directory in (service.benchmark_dir, service.runs_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return service


def test_aggregate_benchmark_uses_one_completed_run(tmp_path):
    service = _eval_service(tmp_path)
    # An earlier run scored 1.0, the newest completed run scores 0.25. A blended
    # average would report something the dashboard's per-question data shows in
    # neither run.
    for run_id, score, updated in (
        ("run_old", 1.0, "2026-10-01T00:00:00Z"),
        ("run_new", 0.25, "2026-10-05T00:00:00Z"),
    ):
        service._persist_benchmark(_record(f"{run_id}-q1", run_id, "Q001", score))
        service.persist_run_manifest({
            "run_id": run_id, "status": "completed",
            "started_at": updated, "updated_at": updated, "total": 1,
        })

    metrics = {m["metric_name"]: m for m in service.aggregate_benchmark()["metrics"]}

    assert metrics["faithfulness"]["computed_count"] == 1
    assert metrics["faithfulness"]["average_score"] == pytest.approx(0.25)


def test_aggregate_benchmark_excludes_a_run_that_never_completed(tmp_path):
    service = _eval_service(tmp_path)
    service._persist_benchmark(_record("done-1", "run_done", "Q001", 0.6))
    service.persist_run_manifest({
        "run_id": "run_done", "status": "completed",
        "started_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "total": 1,
    })
    # An interrupted run that is chronologically newer must not replace it.
    service._persist_benchmark(_record("part-1", "run_partial", "Q001", 0.1))
    service.persist_run_manifest({
        "run_id": "run_partial", "status": "running",
        "started_at": "2026-10-09T00:00:00Z", "updated_at": "2026-10-09T00:00:00Z", "total": 1,
    })

    metrics = {m["metric_name"]: m for m in service.aggregate_benchmark()["metrics"]}

    assert metrics["faithfulness"]["average_score"] == pytest.approx(0.6)


def test_not_applicable_scores_never_become_zero(tmp_path):
    service = _eval_service(tmp_path)
    record = _record("na-1", "run_na", "Q001", 0.5)
    record.metrics = [
        _metric("faithfulness", 0.5),
        _metric("citation_correctness", None, status="not_applicable"),
    ]
    service._persist_benchmark(record)
    service.persist_run_manifest({
        "run_id": "run_na", "status": "completed",
        "started_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "total": 1,
    })

    metrics = {m["metric_name"]: m for m in service.aggregate_benchmark()["metrics"]}

    assert metrics["citation_correctness"]["not_applicable_count"] == 1
    assert not metrics["citation_correctness"]["average_score"]


# ── Employee identifiers must not pin retrieval to the Employee Directory ────

def test_directory_only_employee_ask_keeps_the_single_file_filter():
    from backend.services.metadata_filter import extract_metadata_filter

    assert extract_metadata_filter("What is the official email of EMP001?") == {
        "filename": "Employee_Directory.xlsx"
    }
    assert extract_metadata_filter("What is EMP002's name and designation?") == {
        "filename": "Employee_Directory.xlsx"
    }


def test_project_scoped_employee_ask_is_not_narrowed_to_the_directory():
    """Project Role, Allocation (%) and Reporting Manager live in project_allocation.xlsx.

    Benchmark records show these questions refusing or answering from the wrong
    table because the employee identifier filtered every other source out.
    """
    from backend.services.metadata_filter import extract_metadata_filter

    for question in (
        "What is EMP021's role in Project Orion?",
        "What is EMP001's project role?",
        "Who reports to EMP001 on Project Alpha?",
        "What percentage is EMP002 allocated to Project Alpha?",
    ):
        assert extract_metadata_filter(question) is None, question


def test_other_entity_identifiers_keep_their_single_file_scoping():
    from backend.services.metadata_filter import extract_metadata_filter

    assert extract_metadata_filter("Which team handled INC001?") == {
        "filename": "incident_log.csv"
    }
    assert extract_metadata_filter("What is the status of PRJ004?") == {
        "filename": "project_allocation.xlsx"
    }
