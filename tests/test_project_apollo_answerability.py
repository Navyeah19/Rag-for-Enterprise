"""The imported evaluation question bank must not gain fabricated answers."""
from collections import Counter
from backend.services.evaluation_service import load_benchmark_questions


def test_pdf_question_bank_is_exact_and_has_no_injected_ground_truth():
    questions = load_benchmark_questions()
    assert len(questions) == 300
    assert questions[0].id == "Q001"
    assert questions[-1].id == "Q300"
    assert len({question.id for question in questions}) == 300
    assert len(Counter(question.category for question in questions)) == 15
    assert set(Counter(question.category for question in questions).values()) == {20}
    assert all(question.ground_truth is None for question in questions)
