import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.services.evaluation_service import load_benchmark_questions
import json
from pathlib import Path

qs = load_benchmark_questions()
payload = {
    "metadata": {
        "source": "Querya_New_Dataset_300_Test_Questions.pdf",
        "total_questions": len(qs),
        "category_count": len({q.category for q in qs}),
        "questions_per_category": 20,
        "ground_truth_available": False,
    },
    "questions": [
        {"id": q.id, "category": q.category, "question": q.question,
         "ground_truth": None, "expected_sources": [], "difficulty": q.difficulty}
        for q in qs
    ],
}
Path(__file__).with_name("evaluation_dataset.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"Wrote {len(qs)} exact questions extracted from source PDF")
