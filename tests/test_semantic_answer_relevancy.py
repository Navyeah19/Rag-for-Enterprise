"""Tests for the semantic Answer Relevancy scorer (runs alongside lexical AR)."""

from __future__ import annotations

import pytest

from backend.services import semantic_answer_relevancy as sar
from backend.services.evaluation_metrics import content_tokens, score_answer_relevancy


@pytest.fixture(autouse=True)
def _clear_pair_cache():
    sar._PAIR_CACHE.clear()
    yield
    sar._PAIR_CACHE.clear()


def _lexical_stub(pairs):
    scores = []
    for question, segment in pairs:
        question_tokens = content_tokens(question)
        segment_tokens = content_tokens(segment)
        scores.append(len(question_tokens & segment_tokens) / len(question_tokens) if question_tokens else 0.0)
    return scores


def test_refusal_phrasings_are_not_applicable():
    for answer in (
        "The context does not provide the requested budget figure.",
        "Not found in the current knowledge base.",
        "I could not find that information in the provided documents.",
        "The requested policy is not available in the knowledge base.",
    ):
        result = sar.score_answer_relevancy_semantic("What is the travel budget?", answer)
        assert result.status == "not_applicable", answer
        assert result.score is None
        assert "refusal" in (result.explanation or "").lower()


def test_partial_answer_with_one_refusal_clause_is_still_scored(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", _lexical_stub)
    result = sar.score_answer_relevancy_semantic(
        "What is the travel budget?",
        "The travel budget is 40000. The context does not provide the vendor name.",
    )
    assert result.status == "computed"
    assert result.score is not None


def test_blank_answer_is_not_applicable():
    result = sar.score_answer_relevancy_semantic("What is the travel budget?", "   ")
    assert result.status == "not_applicable"
    assert result.score is None


def test_relevant_answer_scores_above_irrelevant_answer(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", _lexical_stub)
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    question = "Who is employee EMP001?"
    relevant = sar.score_answer_relevancy_semantic(
        question, "Employee EMP001 is Aarav Sharma in Engineering."
    )
    irrelevant = sar.score_answer_relevancy_semantic(
        question, "The printer on the fourth floor is offline."
    )
    assert relevant.status == irrelevant.status == "computed"
    assert relevant.score > irrelevant.score
    assert 0.0 <= irrelevant.score <= 1.0
    assert 0.0 <= relevant.score <= 1.0


def test_composite_weights_sentence_and_shape(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.8 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    result = sar.score_answer_relevancy_semantic("What is the capital of France?", "Paris.")
    assert result.status == "computed"
    assert result.score == pytest.approx(0.7 * 0.8 + 0.3 * 1.0)
    assert "composite = 0.7" in (result.explanation or "")


def test_list_gate_penalises_unitemised_answer(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.9 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    question = "List the employee benefits"
    prose = sar.assess_answer_relevancy(
        question, "The benefits include health insurance and paid leave."
    )
    itemised = sar.assess_answer_relevancy(
        question, "- Health insurance\n- Paid leave"
    )
    assert prose.intent_score < itemised.intent_score
    assert itemised.intent_score == pytest.approx(1.0)
    assert prose.composite < itemised.composite


def test_count_gate_requires_a_quantity(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.5 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    question = "How many employees are in the engineering department?"
    with_number = sar.assess_answer_relevancy(question, "There are 12 engineers.")
    without_number = sar.assess_answer_relevancy(question, "Several engineers work there.")
    assert with_number.intent_score == pytest.approx(1.0)
    assert without_number.intent_score <= 0.5
    assert with_number.composite > without_number.composite


def test_date_gate_requires_a_date(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.5 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    question = "When does the new leave policy take effect?"
    dated = sar.assess_answer_relevancy(question, "It takes effect on 1 March 2026.")
    undated = sar.assess_answer_relevancy(question, "It depends on the approval decision.")
    assert dated.intent_score > undated.intent_score


def test_table_rows_and_bullets_become_segments():
    answer = "| Name | Department |\n|---|---|\n| Aarav | Engineering |\n- EMP002 is Meera"
    segments = sar._segments(answer)
    assert "Name — Department" in segments
    assert "Aarav — Engineering" in segments
    assert "EMP002 is Meera" in segments
    assert all("---" not in segment for segment in segments)


def test_duplicate_sentences_are_scored_once_per_cached_pair(monkeypatch):
    calls: list[tuple[str, ...]] = []

    def recording_stub(pairs):
        calls.append(tuple(segment for _, segment in pairs))
        return [0.5 for _ in pairs]

    monkeypatch.setattr(sar, "_cross_encoder_scores", recording_stub)
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    answer = "The policy covers leave. The policy covers leave."
    first = sar.assess_answer_relevancy("What does the policy cover?", answer)
    second = sar.assess_answer_relevancy("What does the policy cover?", answer)
    assert first.composite == second.composite
    assert calls == [("The policy covers leave.",)]


def test_fallback_to_minilm_when_cross_encoder_unavailable(monkeypatch):
    def broken_cross_encoder(pairs):
        raise RuntimeError("cross encoder unavailable")

    monkeypatch.setattr(sar, "_cross_encoder_scores", broken_cross_encoder)
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.5 for _ in pairs])
    assessment = sar.assess_answer_relevancy("What is the capital of France?", "Paris.")
    assert assessment.status == "computed"
    assert assessment.backend == "minilm-cosine"
    assert 0.0 <= assessment.composite <= 1.0


def test_scorer_unavailable_reports_not_computed(monkeypatch):
    def broken_cross_encoder(pairs):
        raise RuntimeError("cross encoder unavailable")

    def broken_embeddings(pairs):
        raise RuntimeError("embeddings unavailable")

    monkeypatch.setattr(sar, "_cross_encoder_scores", broken_cross_encoder)
    monkeypatch.setattr(sar, "_embedding_scores", broken_embeddings)
    result = sar.score_answer_relevancy_semantic("What is the capital of France?", "Paris.")
    assert result.status == "not_computed"
    assert result.score is None


def test_table_rows_count_as_list_items(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.5 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    answer = (
        "### Employees under Finance\n\n"
        "| ID | Name | Department |\n"
        "|---|---|---|\n"
        "| EMP039 | Rohit Mahajan | Finance |\n"
        "| EMP040 | Ishita Batra | Finance |\n"
    )
    assessment = sar.assess_answer_relevancy("List the employees recorded under Finance.", answer)
    assert sar._count_table_rows(answer) == 2
    assert assessment.intent_score == pytest.approx(1.0)


def test_terse_numeric_answer_is_scored_by_requested_shape(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.0 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    assessment = sar.assess_answer_relevancy(
        "How many incident records are present in the supplied incident log?", "5"
    )
    assert assessment.status == "computed"
    assert assessment.composite == pytest.approx(1.0)
    assert "terse answer" in " ".join(assessment.notes)


def test_unrelated_short_answer_is_not_credited_by_shape(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.0 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    assessment = sar.assess_answer_relevancy(
        "Who is employee EMP001?", "The printer on floor 4 is offline."
    )
    assert assessment.composite == pytest.approx(0.3)
    assert "terse answer" not in " ".join(assessment.notes)


def test_date_gate_accepts_relative_timing(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.5 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    assessment = sar.assess_answer_relevancy(
        "When should an employee's access be reviewed?",
        "Access should be reviewed periodically as part of the access control policy.",
    )
    assert assessment.intent_score == pytest.approx(1.0)


def test_conditional_when_clause_does_not_expect_a_date(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.5 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    assessment = sar.assess_answer_relevancy(
        "Which sources should be checked when a vendor contract scope changes?",
        "The executed contract, approved amendments, and the vendor register.",
    )
    assert assessment.intent_score == pytest.approx(1.0)


def test_semantic_score_does_not_replace_lexical_score(monkeypatch):
    monkeypatch.setattr(sar, "_cross_encoder_scores", lambda pairs: [0.9 for _ in pairs])
    monkeypatch.setattr(sar, "_embedding_scores", lambda pairs: [0.0 for _ in pairs])
    question = "Can unused leave be carried over?"
    answer = "Employees may carry unused leave into the next quarter."
    lexical = score_answer_relevancy(question, answer)
    semantic = sar.score_answer_relevancy_semantic(question, answer)
    assert lexical.metric_name == "answer_relevancy"
    assert semantic.metric_name == "answer_relevancy_semantic"
    assert lexical.status == semantic.status == "computed"
    assert semantic.score > lexical.score
