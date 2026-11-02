import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_PATH = ROOT / "Evaluation" / "ground_truth" / "reference_answers_300.json"


def test_pdf_reference_set_does_not_claim_verification():
    payload = json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))
    questions = payload["questions"]

    assert len(questions) == 300
    assert {item.get("ground_truth_status") for item in questions} == {
        "machine_generated_unreviewed"
    }


def test_summary_reports_with_reference_and_human_approved_counts():
    from backend.routers.admin_router import evaluation_summary

    summary = evaluation_summary(run_id=None, _=None)

    assert "error" not in summary
    assert summary["with_reference"] == 300
    assert summary["human_approved"] == 0
    assert "verified" not in summary
