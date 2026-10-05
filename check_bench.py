import json
import os

with open('Rag1/Evaluation/evaluation_results/runs/smoke25_corrected_20261004.json', 'r', encoding='utf-8') as f:
    run_data = json.load(f)

print(f"{'QID':<5} | {'Rel':<6} | {'Prec':<6} | {'Rec':<6} | {'Faith':<6} | {'Cit':<6} | {'Lat(s)':<6} | {'Question':<40} | {'Answer'}")
print("-" * 120)

for qid, qinfo in run_data['questions'].items():
    rec_id = qinfo['record_id']
    bench_file = f'Rag1/Evaluation/evaluation_results/benchmark/{rec_id}.json'
    if os.path.exists(bench_file):
        with open(bench_file, 'r', encoding='utf-8') as bf:
            b = json.load(bf)
        metrics = {m['metric_name']: m.get('score') for m in b.get('metrics', [])}
        q_txt = (b.get('question') or '')[:38]
        a_txt = (b.get('answer') or '').replace('\n', ' ')[:45]
        lat = (b.get('latency_ms') or 0) / 1000.0
        
        def fmt(val):
            if val is None:
                return "N/A"
            return f"{val*100:.1f}%"

        print(f"{qid:<5} | {fmt(metrics.get('answer_relevancy')):<6} | {fmt(metrics.get('context_precision')):<6} | {fmt(metrics.get('context_recall')):<6} | {fmt(metrics.get('faithfulness')):<6} | {fmt(metrics.get('citation_correctness')):<6} | {lat:<6.1f} | {q_txt:<40} | {a_txt}")
    else:
        print(f"{qid:<5} | Record {rec_id} not found")
