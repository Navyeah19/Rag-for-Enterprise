#!/usr/bin/env python3
"""
Validation script for evaluation_dataset.json
Checks:
- Total questions
- Verified/evaluable questions
- Genuinely not-answerable questions
- Questions changed from not-answerable → verified
- Questions remaining not-answerable
- Counts by category
- Counts by source document
- Questions with missing ground_truth
- Questions with invalid expected_sources
- Duplicate IDs
- Any inconsistent categories
"""

import json
from collections import defaultdict
from pathlib import Path

def validate_evaluation_dataset():
    with open('Evaluation/evaluation_dataset.json', 'r', encoding='utf-8') as f:
        data = json.load(f)

    errors = []
    warnings = []

    # Total questions
    total = len(data['questions'])
    if total != 290:
        errors.append(f"Expected exactly 290 questions, found {total}")

    # Status counts
    verified = sum(1 for q in data['questions'] if q.get('ground_truth_status') == 'verified')
    not_answerable = sum(1 for q in data['questions'] if q.get('ground_truth_status') == 'not_answerable_from_kb')

    # Check for duplicate IDs
    ids = [q['id'] for q in data['questions']]
    if len(ids) != len(set(ids)):
        duplicate_ids = [id for id in ids if ids.count(id) > 1]
        errors.append(f"Duplicate IDs found: {set(duplicate_ids)}")

    # Check verified questions have ground truth
    missing_gt = []
    for q in data['questions']:
        if q.get('ground_truth_status') == 'verified' and not q.get('ground_truth'):
            missing_gt.append(q['id'])
            errors.append(f"{q['id']}: Verified but missing ground_truth")

        if q.get('ground_truth_status') not in ('verified', 'not_answerable_from_kb'):
            errors.append(f"{q['id']}: Invalid ground_truth_status {q.get('ground_truth_status')!r}")
        if q.get('ground_truth_status') == 'not_answerable_from_kb' and q.get('ground_truth'):
            errors.append(f"{q['id']}: Not-answerable but has ground_truth")
        if q.get('is_unanswerable') != (q.get('ground_truth_status') == 'not_answerable_from_kb'):
            errors.append(f"{q['id']}: is_unanswerable conflicts with ground_truth_status")

    # Check expected sources exist
    available_sources = [
        'Employee_Directory.xlsx',
        'floor_plan.png',
        'hr handbook.pdf',
        'incident_log.csv',
        'leave__policy.pdf',
        'Project Portfolio.pptx',
        'project_allocation.xlsx',
        'Software Requirements Specification.docx',
        'Sprint_Meeting_Minutes.md',
        'vendor_contract.docx',
        'security policy.pdf'
    ]

    invalid_sources = defaultdict(list)
    for q in data['questions']:
        if q.get('ground_truth_status') == 'verified' and not q.get('expected_sources'):
            errors.append(f"{q['id']}: Verified but expected_sources is empty")
        for source in q.get('expected_sources', []):
            if source not in available_sources:
                invalid_sources[source].append(q['id'])
            elif not (Path('knowledge_base') / source).is_file():
                errors.append(f"{q['id']}: Expected source does not exist: {source}")

        expected_category = (
            'Cross-Document' if q.get('cross_document') else
            {
                'Employee_Directory.xlsx': 'Employee Directory',
                'floor_plan.png': 'Floor Plan',
                'hr handbook.pdf': 'HR Handbook',
                'incident_log.csv': 'Incident Log',
                'leave__policy.pdf': 'Leave Policy',
                'Project Portfolio.pptx': 'Project Portfolio',
                'project_allocation.xlsx': 'Project Allocation',
                'Software Requirements Specification.docx': 'SRS',
                'Sprint_Meeting_Minutes.md': 'Sprint Minutes',
                'vendor_contract.docx': 'Vendor Contract',
                'security policy.pdf': 'Security Policy',
            }.get((q.get('expected_sources') or [''])[0])
        )
        if q.get('category') != expected_category:
            errors.append(f"{q['id']}: Category {q.get('category')!r} does not match sources/cross_document")

    for source, qids in invalid_sources.items():
        errors.append(f"Invalid expected source '{source}' in questions: {qids[:5]}...")

    # Count by category
    by_category = defaultdict(lambda: {'total': 0, 'verified': 0, 'not_answerable': 0})
    for q in data['questions']:
        cat = q.get('category', 'unknown')
        by_category[cat]['total'] += 1
        if q.get('ground_truth_status') == 'verified':
            by_category[cat]['verified'] += 1
        else:
            by_category[cat]['not_answerable'] += 1

    # Count by source document
    by_source = defaultdict(int)
    for q in data['questions']:
        for source in q.get('expected_sources', []):
            by_source[source] += 1

    # Cross-document count
    cross_doc = sum(1 for q in data['questions'] if q.get('cross_document') == True)

    # Print results
    print("=" * 80)
    print("EVALUATION DATASET VALIDATION REPORT")
    print("=" * 80)

    print("\nOVERALL STATUS")
    print(f"Total questions: {total}")
    print(f"Verified/evaluable: {verified}")
    print(f"Not answerable: {not_answerable}")
    print(f"Cross-document questions: {cross_doc}")

    print("\nBY CATEGORY")
    for cat, counts in sorted(by_category.items()):
        print(f"  {cat}:")
        print(f"    Total: {counts['total']}")
        print(f"    Verified: {counts['verified']}")
        print(f"    Not answerable: {counts['not_answerable']}")

    print("\nBY SOURCE DOCUMENT")
    for source, count in sorted(by_source.items()):
        print(f"  {source}: {count} questions")

    print("\nVALIDATION ERRORS")
    if errors:
        for error in errors:
            print(f"  [ERROR] {error}")
    else:
        print("  [OK] No errors found")

    print("\nVALIDATION WARNINGS")
    if warnings:
        for warning in warnings:
            print(f"  [WARNING] {warning}")
    else:
        print("  [OK] No warnings")

    print("\nSUMMARY")
    print(f"  Total questions: {total}")
    print(f"  Verified: {verified}")
    print(f"  Not answerable: {not_answerable}")
    print(f"  Errors: {len(errors)}")
    print(f"  Warnings: {len(warnings)}")

    if errors:
        print("\n[FAILED] VALIDATION FAILED")
        return False
    else:
        print("\n[PASSED] VALIDATION PASSED")
        return True

if __name__ == '__main__':
    import sys
    sys.exit(0 if validate_evaluation_dataset() else 1)
