from backend.services.evaluation_service import load_benchmark_questions
from collections import Counter
qs = load_benchmark_questions()
assert len(qs) == 300
assert len({q.id for q in qs}) == 300
assert [q.id for q in qs] == [f"Q{i:03}" for i in range(1, 301)]
assert set(Counter(q.category for q in qs).values()) == {20}
print("300 questions, 15 categories x 20, unique sequential IDs")
