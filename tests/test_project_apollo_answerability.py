"""Regression guard for Q120's source-supported answerability decision."""

import json
from pathlib import Path

from openpyxl import load_workbook
from pptx import Presentation


from knowledge_base_paths import knowledge_base_file

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "Evaluation" / "evaluation_dataset.json"


def test_project_apollo_question_remains_unanswerable_without_source_evidence():
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    question = next(item for item in dataset["questions"] if item["id"] == "Q120")
    source_names = question["expected_sources"]

    assert question["category"] == "Project Allocation"
    assert question["question"] == "Who works on Project Apollo?"
    assert question["ground_truth"] is None
    assert question["ground_truth_status"] == "not_answerable_from_kb"
    assert question["is_unanswerable"] is True
    assert source_names == ["project_allocation.xlsx"]

    source_paths = [knowledge_base_file(name) for name in source_names]
    assert all(path.is_file() for path in source_paths)

    workbook = load_workbook(source_paths[0], data_only=True, read_only=True)
    allocation_values = [
        str(value).casefold()
        for sheet in workbook.worksheets
        for row in sheet.iter_rows(values_only=True)
        for value in row
        if value is not None
    ]
    portfolio = Presentation(knowledge_base_file("Project Portfolio.pptx"))
    portfolio_text = "\n".join(
        shape.text
        for slide in portfolio.slides
        for shape in slide.shapes
        if hasattr(shape, "text")
    ).casefold()

    assert not any("apollo" in value for value in allocation_values)
    assert "apollo" not in portfolio_text
