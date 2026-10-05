import json
from pathlib import Path

qs = {q["id"]: q["question"] for q in json.loads(Path("Evaluation/evaluation_dataset.json").read_text(encoding="utf-8"))["questions"]}
for qid in range(221, 291):
    print(f"Q{qid:03d}: {qs[f'Q{qid:03d}']}")
