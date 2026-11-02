"""Drive the official durable benchmark path for a full validation run.

Usage:
    env PYTHONPATH=. EVAL_MAX_CONCURRENCY=3 .venv/Scripts/python.exe tmp/run_full_benchmark.py <run_id> [--ids-file f]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from backend.config import settings
from backend.routers.admin_router import run_benchmark_evaluation
from backend.services.evaluation_service import evaluation_service

BASELINE_RUN_ID = "benchmark_3e4078387a76"


def main() -> None:
    run_id = sys.argv[1]
    ids_file = None
    if "--ids-file" in sys.argv:
        ids_file = Path(sys.argv[sys.argv.index("--ids-file") + 1])

    questions = evaluation_service.load_benchmark_questions()
    if ids_file is not None:
        wanted = {line.strip() for line in ids_file.read_text().splitlines() if line.strip()}
        questions = [q for q in questions if q.id in wanted]
    print(f"[{time.strftime('%H:%M:%S')}] run_id={run_id} questions={len(questions)} "
          f"concurrency={settings.eval_max_concurrency}", flush=True)

    started = time.perf_counter()
    result = run_benchmark_evaluation(run_id, questions)
    elapsed = time.perf_counter() - started
    print(f"[{time.strftime('%H:%M:%S')}] finished in {elapsed:.1f}s: {json.dumps(result, default=str)}",
          flush=True)

    agg = evaluation_service.aggregate_benchmark(run_id=run_id)
    print("AGGREGATE " + json.dumps(agg, default=str), flush=True)
    Path(f"tmp/aggregate_{run_id}.json").write_text(json.dumps(agg, indent=2, default=str))


if __name__ == "__main__":
    main()
