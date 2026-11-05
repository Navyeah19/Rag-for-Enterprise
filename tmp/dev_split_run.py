"""Run the 100-question dev split exactly as the benchmark scores questions.

Usage:
  python tmp/dev_split_run.py [--concurrency 3] [--out tmp/dev100_after_change1]

Answers go through run_agentic_rag with the same arguments as the benchmark
worker, then build_metric_results scores them. Nothing is written under
Evaluation/; results are isolated in --out. N/A is reported twice: excluded
from the mean, and counted as a failure (0.0).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
GT_PATH = ROOT / "Evaluation" / "ground_truth" / "ground_truth_300.json"
BASELINE_RUN = "benchmark_c7e0343579a1"
METRICS = (
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
    "citation_correctness",
    "response_latency",
)
FOCUS_IDS = (
    "Q071", "Q072", "Q073", "Q074", "Q075", "Q157",
    "Q158", "Q182", "Q190", "Q206", "Q207", "Q245",
)


def dev_ids() -> set[str]:
    payload = json.loads(GT_PATH.read_text(encoding="utf-8"))
    return {row["id"] for row in payload["questions"] if row["split"] == "dev"}


def baseline_records() -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for path in (ROOT / "Evaluation" / "evaluation_results" / "benchmark").glob("bench_*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("benchmark_run_id") != BASELINE_RUN:
            continue
        question_id = record.get("question_id")
        stamp = record.get("completed_at") or record.get("timestamp") or ""
        if question_id not in latest or stamp > (
            latest[question_id].get("completed_at") or latest[question_id].get("timestamp") or ""
        ):
            latest[question_id] = record
    return latest


def score_cell(record: dict, metric: str) -> tuple[float | None, str]:
    if metric == "response_latency":
        value = record.get("latency_ms")
        return (float(value), "computed") if value is not None else (None, "not_applicable")
    cell = next((m for m in record.get("metrics") or [] if m.get("metric_name") == metric), None)
    if cell is None:
        return None, "missing"
    status = cell.get("status")
    score = cell.get("score")
    if status == "computed" and score is not None:
        return float(score), status
    return None, status or "missing"


def aggregate(records: list[dict]) -> dict[str, dict]:
    total = len(records)
    result = {}
    for metric in METRICS:
        values = []
        na = 0
        for record in records:
            value, _ = score_cell(record, metric)
            if value is None:
                na += 1
            else:
                values.append(value)
        excluded = statistics.mean(values) if values else None
        as_failure = (sum(values) / total) if total else None
        result[metric] = {
            "excluded": excluded,
            "as_failure": as_failure,
            "computed": len(values),
            "na": na,
            "total": total,
        }
    return result


def run(concurrency: int, out: Path) -> None:
    from backend.services.agent_service import run_agentic_rag
    from backend.services.evaluation_service import (
        build_metric_results,
        extract_rag_artifacts,
        load_benchmark_questions,
    )

    wanted = dev_ids()
    questions = [q for q in load_benchmark_questions() if q.id in wanted]
    if len(questions) != len(wanted):
        raise SystemExit(f"dev split wants {len(wanted)} questions, dataset has {len(questions)}")

    out.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    lock = threading.Lock()

    def run_one(item) -> dict:
        started = time.perf_counter()
        raw = run_agentic_rag(
            question=item.question,
            metadata_filter=None,
            workspace="enterprise",
            use_semantic_cache=False,
        )
        wall_ms = (time.perf_counter() - started) * 1000.0
        artifacts = extract_rag_artifacts(raw)
        latency_ms = artifacts["latency_ms"] if artifacts["latency_ms"] is not None else wall_ms
        metrics = build_metric_results(
            latency_ms=latency_ms,
            ground_truth=item.ground_truth,
            expected_sources=item.expected_sources,
            question=item.question,
            answer=artifacts["answer"],
            contexts=artifacts["contexts"],
            citations=artifacts["citations"],
        )
        return {
            "question_id": item.id,
            "category": item.category,
            "question": item.question,
            "answer": artifacts["answer"],
            "contexts": artifacts["contexts"],
            "citations": artifacts["citations"],
            "latency_ms": latency_ms,
            "metrics": [
                {
                    "metric_name": m.metric_name,
                    "score": m.score,
                    "status": m.status,
                    "explanation": m.explanation,
                }
                for m in metrics
            ],
        }

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {pool.submit(run_one, item): item for item in questions}
        for index, future in enumerate(as_completed(futures), start=1):
            item = futures[future]
            try:
                record = future.result()
            except Exception as exc:  # noqa: BLE001 - a single failure must not stop the split
                record = {
                    "question_id": item.id,
                    "category": item.category,
                    "question": item.question,
                    "answer": "",
                    "contexts": [],
                    "citations": [],
                    "latency_ms": None,
                    "metrics": [],
                    "error": f"{type(exc).__name__}: {exc}",
                }
            with lock:
                records.append(record)
                (out / "records.partial.json").write_text(
                    json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8"
                )
            status = (
                "ERROR " + record["error"][:120]
                if record.get("error")
                else f"ok lat={record['latency_ms']:.0f}ms nch={len(record['contexts'])}"
            )
            print(f"[{index}/{len(questions)}] {item.id} {status}", flush=True)

    wall = time.perf_counter() - started
    records.sort(key=lambda r: r["question_id"])
    (out / "records.json").write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")

    baseline = {
        qid: rec for qid, rec in baseline_records().items() if qid in wanted and rec.get("metrics")
    }
    missing = sorted(wanted - set(baseline))
    base_records = [baseline[qid] for qid in sorted(baseline)]

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "baseline_run": BASELINE_RUN,
        "questions": len(records),
        "errors": sum(1 for r in records if r.get("error")),
        "wall_seconds": wall,
        "new": aggregate(records),
        "baseline": aggregate(base_records),
        "baseline_missing_ids": missing,
        "per_question": {},
    }

    by_id = {r["question_id"]: r for r in records}
    for qid in FOCUS_IDS:
        new = by_id.get(qid)
        old = baseline.get(qid)
        entry = {
            "in_dev_split": qid in wanted,
            "new_answer": new.get("answer") if new else None,
            "old_answer": old.get("answer") if old else None,
            "new": {m: (score_cell(new, m)[0] if new else None) for m in METRICS},
            "old": {m: (score_cell(old, m)[0] if old else None) for m in METRICS},
            "new_status": {m: (score_cell(new, m)[1] if new else "not_run") for m in METRICS},
            "old_status": {m: (score_cell(old, m)[1] if old else "missing") for m in METRICS},
        }
        report["per_question"][qid] = entry

    regressions = []
    for qid in sorted(wanted):
        new, old = by_id.get(qid), baseline.get(qid)
        if not new or not old:
            continue
        new_faith, new_status = score_cell(new, "faithfulness")
        old_faith, old_status = score_cell(old, "faithfulness")
        if new_faith is None:
            continue
        if old_faith is None or new_faith < old_faith - 1e-9:
            regressions.append({
                "question_id": qid,
                "question": new["question"],
                "old_status": old_status,
                "old_faithfulness": old_faith,
                "new_status": new_status,
                "new_faithfulness": new_faith,
                "old_answer": old.get("answer") or "",
                "new_answer": new.get("answer") or "",
            })
    report["faithfulness_changes_for_the_worse"] = regressions

    improvements = []
    for qid in sorted(wanted):
        new, old = by_id.get(qid), baseline.get(qid)
        if not new or not old:
            continue
        for metric in METRICS:
            new_value, _ = score_cell(new, metric)
            old_value, _ = score_cell(old, metric)
            if new_value is None or old_value is None:
                continue
            if abs(new_value - old_value) > 1e-9:
                improvements.append({
                    "question_id": qid,
                    "metric": metric,
                    "old": old_value,
                    "new": new_value,
                    "delta": new_value - old_value,
                })
    report["per_question_metric_changes"] = improvements

    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")

    print(f"\n=== {len(records)} dev questions, {report['errors']} errors, wall={wall:.0f}s ===")
    print(f"{'metric':22s} {'new(excl)':>10s} {'base(excl)':>10s} {'delta':>8s} "
          f"{'new(asfail)':>12s} {'base(asfail)':>12s} {'n':>4s} {'NA':>3s}")
    for metric in METRICS:
        n = report["new"][metric]
        b = report["baseline"][metric]
        def show(value, scale, suffix=""):
            return "N/A" if value is None else f"{value * scale:.2f}{suffix}"

        if metric == "response_latency":
            delta = (
                "N/A"
                if n["excluded"] is None or b["excluded"] is None
                else f"{(n['excluded'] - b['excluded']) / 1000:+.2f}s"
            )
            print(f"{metric:22s} {show(n['excluded'], 0.001, 's'):>10s} "
                  f"{show(b['excluded'], 0.001, 's'):>10s} {delta:>8s} "
                  f"{show(n['as_failure'], 0.001, 's'):>12s} "
                  f"{show(b['as_failure'], 0.001, 's'):>12s} "
                  f"{n['computed']:4d} {n['na']:3d}")
        else:
            delta = (
                "N/A"
                if n["excluded"] is None or b["excluded"] is None
                else f"{(n['excluded'] - b['excluded']) * 100:+.2f}"
            )
            print(f"{metric:22s} {show(n['excluded'], 100, '%'):>10s} "
                  f"{show(b['excluded'], 100, '%'):>10s} {delta:>8s} "
                  f"{show(n['as_failure'], 100, '%'):>12s} "
                  f"{show(b['as_failure'], 100, '%'):>12s} "
                  f"{n['computed']:4d} {n['na']:3d}")
    print(f"\nwrote {out / 'records.json'} and {out / 'report.json'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--out", type=Path, default=ROOT / "tmp" / "dev100_after_change1")
    args = parser.parse_args()
    run(args.concurrency, args.out)
