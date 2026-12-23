import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.services.evaluation_service import load_benchmark_questions
qs = load_benchmark_questions()
Path("Evaluation/_questions_audit.txt").write_text("\n".join(f"{q.id}\t{q.category}\t{q.question}" for q in qs) + "\n", encoding="utf-8")
print(f"Wrote audit for {len(qs)} PDF questions")
