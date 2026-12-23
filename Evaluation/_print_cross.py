import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.services.evaluation_service import load_benchmark_questions
from collections import Counter
qs = load_benchmark_questions()
print(Counter(q.category for q in qs))
