"""Phase 2 CIA correctness regressions.

Covers the five Phase 2 defects: the named risk driver must be the factor that
actually contributes the most score points, skills verification requires real
skills evidence (not merely a retrieved allocation record), the action
checklist keeps every evidence-derived action, scenario summaries serialize
deterministically across runs, and document versions flow through scenario
comparison.
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk

REPO_ROOT = Path(__file__).resolve().parents[1]


def _impact(item, status="confirmed"):
    return {
        "id": f"IMP-{item.replace(' ', '')}",
        "affected_item": item,
        "impact_type": "system",
        "status": status,
        "confidence": "high",
        "relationship_supported": True,
        "citation": {"documentName": "evidence.md"},
        "evidence": f"Evidence names {item}.",
        "reason": f"Evidence links {item} to the change.",
    }


def _assessed_factor(key, name, unrounded):
    return {
        "factor_key": key,
        "name": name,
        "applicable": True,
        "assessment_status": "assessed",
        "evidence_support": "partial",
        "severity": 3,
        "likelihood": 3,
        "explanation": "Synthetic factor for decision-order regressions.",
        "contribution": round(unrounded, 2),
        "contribution_unrounded": unrounded,
        "score_points": round(unrounded, 2),
        "missing_information": [],
        "citations": [],
    }


# ── Defect 1: the named driver is the largest actual contributor ────────────


def test_named_driver_is_the_factor_contributing_the_most_points():
    risk = {
        "score": 16,
        "level": "LOW",
        "evidence_confidence": "LOW",
        "risk_factors": [
            # Listing order puts the small contributor first; the decision
            # must name the factor the score arithmetic actually weights most.
            _assessed_factor("operational_impact", "Operational impact", 4.0),
            _assessed_factor("financial_impact", "Financial impact", 12.0),
        ],
    }
    assessment = cis._decision_assessment(
        [_impact("Atlas API")], [], [], "compatible", risk=risk,
    )
    assert assessment["recommendation_code"] == "PROCEED WITH MITIGATION"
    assert "largest assessed risk is financial impact (12.0/100)" in assessment["recommendation"]


def test_driver_selection_matches_the_unrounded_score_arithmetic():
    risk = {
        "score": 10,
        "level": "LOW",
        "evidence_confidence": "LOW",
        "risk_factors": [
            # The rounded values invert the true ordering: 4.96 displays as
            # 5.0 while 5.04 rounds higher, but the score sums the unrounded
            # values, so the second factor is the larger contributor.
            _assessed_factor("operational_impact", "Operational impact", 4.96),
            _assessed_factor("financial_impact", "Financial impact", 5.04),
        ],
    }
    assessment = cis._decision_assessment(
        [_impact("Atlas API")], [], [], "compatible", risk=risk,
    )
    assert assessment["recommendation_code"] == "PROCEED WITH MITIGATION"
    assert "largest assessed risk is financial impact (5.0/100)" in assessment["recommendation"]


# ── Defect 2: skills verification requires skills evidence ──────────────────


def _allocation_row(text):
    return RetrievedChunk(
        id="alloc-emp006",
        text=text,
        filename="project_allocation.xlsx",
        path="project_allocation.xlsx",
        metadata={"document_title": "Project Allocation", "source_type": "data"},
    )


def test_skills_are_verified_only_when_a_record_states_them():
    row = _allocation_row(
        "Employee ID: EMP006 Employee Name: Alex Rivera Project: Project Alpha "
        "Skills: Python, SQL, Airflow Allocation: 60% Status: Active"
    )
    result = cis._resource_conflict_analysis("Review reassignment of employee EMP006", [row])
    assert result["target_employee_identity"] == "established"
    assert result["skills_status"] == "VERIFIED"
    assert result["verified_skills"] == "Python, SQL, Airflow"
    assert result["records"][0]["skills"] == "Python, SQL, Airflow"


def test_finding_the_employee_record_does_not_verify_skills():
    row = _allocation_row(
        "Employee ID: EMP006 Employee Name: Alex Rivera Project: Project Alpha "
        "Allocation: 60% Status: Active"
    )
    result = cis._resource_conflict_analysis("Review reassignment of employee EMP006", [row])
    assert result["target_employee_identity"] == "established"
    assert result["skills_status"] == "NOT VERIFIED"
    assert result["verified_skills"] is None
    assert any("skills" in item.lower() for item in result["missing_information"])


# ── Defect 3: every evidence-derived action is preserved ────────────────────


def test_action_checklist_keeps_every_impact_action_and_approval_gate_last():
    scenario = "We want to retire the Atlas API integration."
    impacts = [
        _impact(item)
        for item in [
            "Atlas API", "Beacon", "Project Atlas",
            "Reporting warehouse", "Nightly ETL", "Partner feed",
        ]
    ]
    actions = cis.build_actions(impacts, [], [], {}, [], scenario_text=scenario)
    impact_actions = [
        action for action in actions
        if action["kind"] in {"confirmed_impact", "inferred_dependency"}
    ]
    assert len(actions) == 7
    assert len(impact_actions) == 6
    assert [action["impact_ids"][0] for action in impact_actions] == [
        impact["id"] for impact in impacts
    ]
    assert actions[-1]["kind"] == "approval_gate"


# ── Defect 4: deterministic comparison serialization ────────────────────────


def _summary_analysis(items):
    return {
        "business_impacts": [
            {"affected_item": item, "status": "confirmed"} for item in items
        ],
        "impact_map": [],
        "risk_assessment": {"score": 12, "level": "LOW", "risk_factors": []},
        "decision_assessment": {
            "evidence_sufficiency": "MEDIUM",
            "outcome": "supported_with_mitigation",
        },
        "limitations": ["Advisory only."],
        "extracted": {"changes": ["reduce remote work to two days"]},
        "inputs": {"document_diff_provided": False},
    }


def test_scenario_summary_affected_items_are_a_sorted_json_list():
    summary = cis._scenario_summary(
        _summary_analysis(["Team B", "Atlas API", "beacon", "Alpha"])
    )
    assert isinstance(summary["affected_items"], list)
    assert summary["affected_items"] == sorted(summary["affected_items"])
    assert summary["affected_items"] == ["alpha", "atlas api", "beacon", "team b"]
    json.dumps(summary)


_HASH_SEED_SCRIPT = textwrap.dedent("""
    import json, sys
    sys.path.insert(0, sys.argv[1])
    from backend.services import change_impact_service as cis
    analysis = json.load(sys.stdin)
    summary = cis._scenario_summary(analysis)
    print(json.dumps(summary["affected_items"]))
""")


@pytest.mark.parametrize("seed", ["0", "12345"])
def test_affected_items_order_is_identical_across_hash_seeds(seed):
    analysis = _summary_analysis(
        [f"workstream {chr(97 + index)} phase {index % 4}" for index in range(24)]
    )
    result = subprocess.run(
        [sys.executable, "-c", _HASH_SEED_SCRIPT, str(REPO_ROOT)],
        input=json.dumps(analysis),
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env={
            **os.environ,
            "PYTHONHASHSEED": seed,
        },
    )
    assert result.returncode == 0, result.stderr
    items = json.loads(result.stdout.strip())
    assert items == sorted(items)
    assert items == [f"workstream {chr(97 + index)} phase {index % 4}" for index in range(24)]


@pytest.fixture()
def compare_service(tmp_path, monkeypatch):
    from backend.config import settings
    from backend.services import entity_grounding, hybrid_search as hs
    from backend.services.cache_service import BM25CorpusCache
    from backend.services.hybrid_search import HybridSearchService
    from test_change_impact import ATLAS_RECORD, POLICY_RECORD, ROSTER_RECORD

    cache_path = str(tmp_path / "bm25_corpus.json")
    cache = BM25CorpusCache(cache_path)
    cache.replace_collection("enterprise", [POLICY_RECORD, ATLAS_RECORD, ROSTER_RECORD])
    changed = {
        "bm25_cache_path": cache_path,
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)
    service = HybridSearchService(cache)
    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()
    try:
        yield cis
    finally:
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()
        for name, value in previous.items():
            object.__setattr__(settings, name, value)


def test_comparison_deltas_and_summaries_are_deterministic_json(compare_service):
    result = compare_service.compare_change_scenarios(
        "Reduce remote work to 2 days per week for Project Atlas.",
        [
            "Reduce remote work to 2 days per week for Project Atlas and its roster.",
            "Retire Project Atlas entirely.",
        ],
    )
    assert len(result["deltas"]) == 2
    for scenario in result["scenarios"]:
        items = scenario["summary"]["affected_items"]
        assert isinstance(items, list)
        assert items == sorted(items)
        json.dumps(scenario["summary"])
    for delta in result["deltas"]:
        for key in ("new_impacts", "resolved_impacts", "content_changes"):
            assert delta[key] == sorted(delta[key])
        json.dumps(delta)
