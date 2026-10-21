import json

with open('Rag1/Evaluation/evaluation_dataset.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

questions = data if isinstance(data, list) else data.get('questions', [])
for q in questions:
    if q.get('category') == 'Floor Plan':
        print(f"{q['id']} | {q['question']} -> {q.get('ground_truth')}")
