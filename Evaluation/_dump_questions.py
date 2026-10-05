import json
from pathlib import Path

qs = json.loads(Path("Evaluation/evaluation_dataset.json").read_text(encoding="utf-8"))["questions"]
out = []
for q in qs:
    sources = ",".join(q.get("expected_sources") or [])
    out.append(f"{q['id']}\t{q['category']}\t{q['question']}\t{sources}\tunans={q.get('is_unanswerable')}")
Path("Evaluation/_questions_audit.txt").write_text("\n".join(out), encoding="utf-8")
print("wrote", len(out))
