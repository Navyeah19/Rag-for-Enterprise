from backend.services.evaluation_service import load_benchmark_questions
from collections import Counter

questions = load_benchmark_questions()
counts = Counter(question.category for question in questions)
assert len(questions) == 300
assert len(counts) == 15 and set(counts.values()) == {20}
print(f"Valid: {len(questions)} questions; {len(counts)} categories x 20")
