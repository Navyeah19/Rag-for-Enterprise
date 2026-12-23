"""Change Impact & Risk Analyzer — service-level regressions.

All expectations are derived from the fixture corpus itself: whether an impact
is confirmed must follow from what the seeded documents actually say, never
from constants baked into the assertions. Retrieval runs fully offline over a
seeded BM25 cache (semantic search disabled), the LLM is faked or disabled,
and the service must stay read-only.
"""

from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.services import change_impact_service as cis
from backend.services import entity_grounding, hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk

# ── Fixture corpus ───────────────────────────────────────────────────────────

POLICY_RECORD = {
    "id": "policy:001",
    "text": (
        "Remote Work Policy. Employees may work remotely up to 3 days per week. "
        "The People Operations team owns this policy. Policy violations require "
        "manager review. This policy applies to all departments."
    ),
    "filename": "remote_work_policy.md",
    "path": "remote_work_policy.md",
    "metadata": {
        "document_title": "Remote Work Policy",
        "source_type": "document",
        "filename": "remote_work_policy.md",
    },
}

ATLAS_RECORD = {
    "id": "atlas:001",
    "text": (
        "Project Atlas Charter. Project Atlas delivers the Beacon data "
        "integration. The Atlas API integration with Beacon syncs daily through "
        "the reporting platform system. Project Atlas runs until 2026-12-31."
    ),
    "filename": "project_atlas.md",
    "path": "project_atlas.md",
    "metadata": {
        "document_title": "Project Atlas Charter",
        "source_type": "document",
        "filename": "project_atlas.md",
    },
}

ROSTER_RECORD = {
    "id": "roster:001",
    "text": (
        "Atlas Team Roster.\n"
        "Employee ID: EMP501\n"
        "Assigned Team: Cyber Security\n"
        "Project ID: PRJ010\n"
        "Project Name: Atlas\n"
        "Role: Engineer"
    ),
    "filename": "atlas_team.xlsx",
    "path": "atlas_team.xlsx",
    "metadata": {
        "document_title": "Atlas Team Roster",
        "source_type": "data",
        "filename": "atlas_team.xlsx",
    },
}

PROCEDURE_RECORD = {
    "id": "procedure:001",
    "text": (
        "Deployment Procedure. The deployment procedure requires two approvals "
        "before promoting a build to the production system. The reporting "
        "platform system is deployed weekly."
    ),
    "filename": "deployment_procedure.md",
    "path": "deployment_procedure.md",
    "metadata": {
        "document_title": "Deployment Procedure",
        "source_type": "document",
        "filename": "deployment_procedure.md",
    },
}

ONCALL_ALLOWED_RECORD = {
    "id": "oncall:v1",
    "text": (
        "On-call policy: The handbook permits engineers on-call compensation "
        "of 2 percent."
    ),
    "filename": "oncall_policy_v1.md",
    "path": "oncall_policy_v1.md",
    "metadata": {
        "document_title": "On-call Policy v1",
        "source_type": "document",
        "filename": "oncall_policy_v1.md",
    },
}

ONCALL_PROHIBITED_RECORD = {
    "id": "oncall:v2",
    "text": (
        "On-call policy: Engineers are prohibited from receiving on-call "
        "compensation."
    ),
    "filename": "oncall_policy_v2.md",
    "path": "oncall_policy_v2.md",
    "metadata": {
        "document_title": "On-call Policy v2",
        "source_type": "document",
        "filename": "oncall_policy_v2.md",
    },
}


def _fixture_records() -> list[dict]:
    return [
        POLICY_RECORD,
        ATLAS_RECORD,
        ROSTER_RECORD,
        PROCEDURE_RECORD,
    ]


@pytest.fixture()
def impact_service(tmp_path, monkeypatch):
    """Offline analyzer: seeded BM25 corpus, no semantic search, no LLM."""
    cache = BM25CorpusCache(str(tmp_path / "bm25_corpus.json"))
    cache.replace_collection("enterprise", _fixture_records())
    service = HybridSearchService(cache)

    changed = {
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)

    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()
    try:
        yield service
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def _analyze(service, scenario, **kwargs):
    return cis.analyze_change_impact(scenario, **kwargs)


def _by_item(analysis, item: str) -> dict | None:
    for impact in analysis["impact_map"]:
        if impact["affected_item"].lower() == item.lower():
            return impact
    return None


# ── Document version diffing ─────────────────────────────────────────────────


def test_document_version_diff_produces_explicit_changes(impact_service):
    changes = cis.diff_documents(
        "Employees may work remotely up to 3 days per week.",
        "Employees may work remotely up to 2 days per week.",
    )
    assert len(changes) == 1
    assert "3" in changes[0] and "2" in changes[0]


def test_document_versions_feed_the_analysis(impact_service):
    analysis = _analyze(
        impact_service,
        "Apply the updated remote work policy.",
        current_document="Employees may work remotely up to 3 days per week.",
        proposed_document="Employees may work remotely up to 2 days per week.",
    )
    assert analysis["inputs"]["document_diff_provided"] is True
    assert any("3" in change and "2" in change for change in analysis["inputs"]["explicit_changes_from_diff"])
    policy = _by_item(analysis, "remote_work_policy.md")
    assert policy is not None and policy["status"] == "confirmed"


# ── Policy scenario ──────────────────────────────────────────────────────────


def test_policy_scenario_confirms_policy_impact(impact_service):
    analysis = _analyze(
        impact_service,
        "What if we reduce remote work from 3 days to 2 days per week for all departments?",
    )
    policy = _by_item(analysis, "remote_work_policy.md")
    assert policy is not None
    assert policy["status"] == "confirmed"
    assert policy["impact_type"] == "policy"
    assert policy["citation"]["documentName"] == "remote_work_policy.md"
    assert policy["evidence"]
    assert analysis["decision_assessment"]["human_review_required"] is True
    assert analysis["decision_assessment"]["feasibility_established"] is False


def test_inferred_impact_when_evidence_lacks_change_link(impact_service):
    # The policy document names People Operations but shares no change content
    # with the scenario, so the impact must stay inferred.
    scenario = "People Operations adopts a new recruiting tool."
    analysis = _analyze(impact_service, scenario)
    entity = _by_item(analysis, "People Operations")
    assert entity is not None
    assert entity["status"] == "inferred"
    assert entity["matched_change_terms"] == []
    assert entity["citation"] is not None


# ── Project dependencies ─────────────────────────────────────────────────────


def test_project_dependency_confirmed_with_citation(impact_service):
    analysis = _analyze(
        impact_service,
        "We want to retire Project Atlas and the Atlas API integration with Beacon.",
    )
    atlas = _by_item(analysis, "Project Atlas")
    assert atlas is not None
    assert atlas["status"] == "confirmed"
    assert atlas["impact_type"] == "project"
    assert atlas["citation"]["documentName"] in {"project_atlas.md", "atlas_team.xlsx"}
    beacon = _by_item(analysis, "Beacon")
    assert beacon is not None and beacon["status"] == "confirmed"


def test_owner_role_only_when_evidence_supports_it(impact_service):
    analysis = _analyze(
        impact_service,
        "We want to retire Project Atlas and reassign its roster.",
    )
    actions = analysis["action_checklist"]
    owners = {action["owner"] for action in actions}
    assert "Cyber Security" in owners
    evidenced = [action for action in actions if action["owner"] == "Cyber Security"]
    assert all("atlas_team.xlsx" in (action["owner_evidence"] or "") for action in evidenced)
    # The remaining actions must not invent owners. The approval gate names a
    # required governance role, not a person or team attributed by evidence.
    assert all(
        action["owner"] == "Not established by evidence"
        or action["owner_evidence"]
        or action["kind"] == "approval_gate"
        for action in actions
    )


# ── Missing evidence ─────────────────────────────────────────────────────────


def test_missing_evidence_stays_hypothetical_and_is_disclosed(impact_service):
    analysis = _analyze(
        impact_service,
        "What if we migrate Project Zeta to the Aurora platform?",
    )
    zeta = _by_item(analysis, "Project Zeta")
    assert zeta is not None
    assert zeta["status"] == "unresolved"
    assert zeta["citation"] is None
    assert zeta["evidence"] is None
    aurora = _by_item(analysis, "Aurora")
    assert aurora is not None and aurora["status"] == "unresolved"
    joined = " ".join(analysis["limitations"]).lower()
    assert "project zeta" in joined and "aurora" in joined
    # No confirmed impact may exist without a supporting chunk.
    for impact in analysis["impact_map"]:
        if impact["status"] == "confirmed":
            assert impact["chunk_id"] is not None and impact["evidence"]


def test_hypothetical_impact_scores_below_confirmed(impact_service):
    confirmed = {
        "id": "IMP-001", "affected_item": "X", "impact_type": "policy",
        "status": "confirmed", "confidence": "high", "conflict": False,
        "unresolved_assumptions": [],
    }
    potential = dict(confirmed, status="potential", confidence="low")
    a = cis.score_risk([confirmed], [], [])
    b = cis.score_risk([potential], [], [])
    assert a["score"] > b["score"] == 0


# ── Conflicting sources ──────────────────────────────────────────────────────


def test_conflicting_sources_flagged_and_lower_evidence_confidence(impact_service, monkeypatch):
    monkeypatch.setattr(
        hs, "hybrid_search_service",
        HybridSearchService(_conflict_cache(impact_service)),
        raising=True,
    )
    hs.hybrid_search_service._bm25_indexes.clear()
    analysis = _analyze(
        impact_service,
        "We plan to change the on-call compensation policy for engineers.",
    )
    assert analysis["evidence"]["situation"] == "conflict"
    assert analysis["evidence"]["conflicts"], "expected the two on-call versions to conflict"
    conflicting = [impact for impact in analysis["impact_map"] if impact["conflict"]]
    assert conflicting
    # Conflicts are reported through evidence confidence, not a score penalty.
    assert analysis["risk_assessment"]["evidence_confidence"] == "LOW"
    assert analysis["risk_assessment"]["conflicts_detected"] >= 1


def _conflict_cache(impact_service):
    cache = BM25CorpusCache(str(impact_service._cache._path))
    # Filler records keep the corpus large enough for BM25 idf and the
    # evidence relevance floors to behave as they do in production.
    fillers = [
        {
            "id": f"filler:{index}",
            "text": text,
            "filename": f"filler_{index}.md",
            "path": f"filler_{index}.md",
            "metadata": {"document_title": f"Filler {index}", "filename": f"filler_{index}.md"},
        }
        for index, text in enumerate(
            [
                "Finance quarterly revenue targets and budget reviews.",
                "Sales onboarding checklist for new regional partners.",
                "Support escalation workflow for tier two tickets.",
                "Procurement vendor evaluation scorecards.",
                "Facilities parking allocation waitlist process.",
            ],
            start=1,
        )
    ]
    cache.replace_collection(
        "enterprise",
        [ONCALL_ALLOWED_RECORD, ONCALL_PROHIBITED_RECORD, *fillers],
    )
    return cache


# ── Risk scoring ─────────────────────────────────────────────────────────────


def test_risk_formula_is_documented_and_deterministic(impact_service):
    analysis = _analyze(
        impact_service,
        "We want to retire Project Atlas and reduce remote work to 2 days per week.",
    )
    risk = analysis["risk_assessment"]
    assert risk["formula"] == cis.RISK_FORMULA
    assert risk["weights"]["factor_defaults"] == {
        key: value["default_weight"] for key, value in cis.RISK_FACTOR_DEFAULTS.items()
    }
    assert risk["risk_factors"]
    manual = sum(entry["score_points"] for entry in risk["contributions"])
    assert risk["score"] == round(manual)
    repeat = _analyze(
        impact_service,
        "We want to retire Project Atlas and reduce remote work to 2 days per week.",
    )
    assert repeat["risk_assessment"]["score"] == risk["score"]


def test_risk_contribution_math(impact_service):
    impacts = [
        {"id": "IMP-001", "affected_item": "P", "impact_type": "policy",
         "status": "confirmed", "confidence": "high", "conflict": False,
         "unresolved_assumptions": []},
        {"id": "IMP-002", "affected_item": "T", "impact_type": "team",
         "status": "inferred", "confidence": "low", "conflict": True,
         "unresolved_assumptions": []},
    ]
    conflicts = [{"topic": "t", "sources": ["a", "b"]}]
    risk = cis.score_risk(impacts, conflicts, ["assume nothing breaks"])
    assessed = [
        factor for factor in risk["risk_factors"]
        if factor["applicable"] and factor["assessment_status"] == "assessed"
    ]
    assert assessed, "expected at least one assessable factor"
    for factor in assessed:
        expected = round(
            factor["normalized_weight"] * (factor["severity"] / 5.0)
            * (factor["likelihood"] / 5.0) * 100.0,
            2,
        )
        assert factor["contribution"] == expected
    assert risk["score"] == round(sum(factor["score_points"] for factor in assessed))
    assert risk["evidence_confidence"] == "LOW"
    assert risk["evidence_uncertainty"]["unresolved_assumption_count"] == 1


# ── Citation validity ────────────────────────────────────────────────────────


def test_every_evidence_backed_impact_cites_a_retrieved_chunk(impact_service):
    analysis = _analyze(
        impact_service,
        "We want to retire Project Atlas, reduce remote work, and update the deployment procedure.",
    )
    valid_ids = {impact["chunk_id"] for impact in analysis["impact_map"] if impact["chunk_id"]}
    assert valid_ids, "expected at least one evidence-backed impact"
    detail_docs = {detail["filename"] for detail in analysis["citations"]}
    for impact in analysis["impact_map"]:
        if impact["status"] in {"confirmed", "inferred"}:
            assert impact["chunk_id"] in valid_ids
            assert impact["citation"]["documentName"]
            assert impact["citation"]["id"] == impact["chunk_id"]
            assert impact["evidence"]
            # The cited document is part of the retrieved evidence set.
            assert impact["citation"]["filename"] in detail_docs


# ── Scenario comparison ──────────────────────────────────────────────────────


def test_scenario_comparison_ranks_and_computes_deltas(impact_service):
    comparison = cis.compare_change_scenarios(
        "Reduce remote work to 2 days per week for Project Atlas only.",
        [
            "Reduce remote work to 2 days per week for everyone.",
            "Reduce remote work to 2 days per week; People Operations publishes an updated Remote Work Policy.",
        ],
    )
    scores = {s["label"]: s["summary"]["risk_score"] for s in comparison["scenarios"]}
    assessable = {
        s["label"]: s["summary"].get("risk_score_assessable", True)
        for s in comparison["scenarios"]
    }
    expected_ranking = [
        s["label"]
        for s in sorted(
            comparison["scenarios"],
            key=lambda s: (0 if assessable[s["label"]] else 1, scores[s["label"]]),
        )
    ]
    assert comparison["ranking"] == expected_ranking
    assert len(comparison["deltas"]) == 2
    for delta in comparison["deltas"]:
        comparable = assessable[delta["label"]] and assessable["current"]
        if comparable:
            assert delta["risk_score_delta"] == round(
                scores[delta["label"]] - scores["current"], 4
            )
        else:
            # An unassessed scenario has no evidence-based score to compare.
            assert delta["risk_score_delta"] is None
    assert comparison["governance"]["human_approval_required"] is True


def test_comparison_requires_two_alternatives(impact_service):
    with pytest.raises(ValueError):
        cis.compare_change_scenarios("current", ["only-one"])


def test_unassessed_scenario_is_never_ranked_as_lowest_risk(impact_service, monkeypatch):
    def fake_analysis(item: str) -> dict:
        assessable = item != "no evidence"
        score = 0 if not assessable else 10.0
        return {
            "input": item,
            "business_impacts": [],
            "impact_map": [],
            "risk_assessment": {
                "score": score,
                "display_score": score if assessable else None,
                "score_assessable": assessable,
                "level": "LOW" if assessable else "NOT ASSESSED",
                "display_level": "LOW" if assessable else "NOT ASSESSED",
                "evidence_confidence": "LOW",
                "risk_factors": [],
            },
            "decision_assessment": {},
            "limitations": [],
            "extracted": {},
            "inputs": {},
        }

    monkeypatch.setattr(
        cis,
        "analyze_change_impact",
        lambda scenario, **_: fake_analysis(scenario),
    )
    comparison = cis.compare_change_scenarios(
        "assessed current", ["unassessed alternative", "no evidence"],
    )
    # The unassessed scenario must sort after every assessable scenario,
    # regardless of its numeric placeholder score.
    assert comparison["ranking"] == ["current", "alternative_1", "alternative_2"]
    assert "listed last, not as lower risk" in comparison["ranking_note"]
    assert comparison["deltas"][0]["risk_score_delta"] == 0.0
    assert comparison["deltas"][1]["risk_score_delta"] is None
    assert comparison["deltas"][1]["risk_score_delta_assessable"] is False
    assert comparison["scenarios"][2]["summary"]["risk_score_display"] is None
    assert comparison["scenarios"][2]["summary"]["risk_level_display"] == "NOT ASSESSED"


# ── LLM extraction ───────────────────────────────────────────────────────────


def test_llm_extraction_used_when_it_returns_valid_json(impact_service, monkeypatch):
    from backend.services import llm_service

    def fake_generate(prompt):
        return (
            '{"changes": ["Retire the Atlas API integration."], '
            '"assumptions": ["Assume the Cyber Security team is informed."], '
            '"affected_entities": ["Atlas API", "People Operations"], '
            '"constraints": [], "search_queries": ["Atlas API integration"]}'
        )

    monkeypatch.setattr(llm_service, "generate_text", fake_generate)
    object.__setattr__(settings, "change_impact_use_llm", True)
    try:
        elements = cis.extract_change_elements("retire the atlas api integration", [])
    finally:
        object.__setattr__(settings, "change_impact_use_llm", False)
    assert elements.source == "llm"
    assert "People Operations" in elements.entities
    assert elements.assumptions


def test_llm_failure_falls_back_to_heuristic(impact_service, monkeypatch):
    from backend.services import llm_service
    from backend.services.providers.base import ProviderError

    def failing_generate(prompt):
        raise ProviderError("offline")

    monkeypatch.setattr(llm_service, "generate_text", failing_generate)
    elements = cis.extract_change_elements(
        "We want to retire Project Atlas.", []
    )
    assert elements.source == "heuristic"
    assert "Project Atlas" in elements.entities


# ── Read-only guarantee ──────────────────────────────────────────────────────


def test_analysis_is_advisory_and_reports_no_external_actions(impact_service):
    analysis = _analyze(impact_service, "We want to retire Project Atlas.")
    assert analysis["governance"]["human_approval_required"] is True
    assert analysis["governance"]["external_actions"] == []
    assert analysis["governance"]["advisory_only"] is True
    assert any("advisory" in limitation for limitation in analysis["limitations"])


def test_empty_input_is_rejected(impact_service):
    with pytest.raises(ValueError):
        cis.analyze_change_impact("")


def test_decision_assessment_requires_verification_for_unresolved_impacts():
    assessment = cis._decision_assessment(
        impacts=[
            {"affected_item": "Policy A", "status": "confirmed", "reason": "Named in evidence",
             "evidence": "Policy A applies", "citation": {"documentName": "policy.md"}},
            {"affected_item": "System B", "status": "potential", "reason": "No evidence found",
             "evidence": None, "citation": None},
        ],
        conflicts=[],
        assumptions=["The maintenance window is available"],
        situation="compatible",
    )
    assert assessment["outcome"] == "requires_verification"
    assert assessment["evidence_sufficiency"] == "LOW"
    assert assessment["feasibility_established"] is False
    assert assessment["verified_findings"][0]["citation"]["documentName"] == "policy.md"
    assert assessment["evidence_gaps"][0]["item"] == "System B"
    assert assessment["scenario_assumptions_to_validate"]


@pytest.mark.parametrize(
    ("impacts", "conflicts", "situation", "expected"),
    [
        ([], [], "missing", "insufficient_evidence"),
        ([{"affected_item": "A", "status": "confirmed"}], [{"topic": "deadline", "sources": ["a", "b"]}], "conflicting", "conflicting_evidence"),
        ([{"affected_item": "A", "status": "confirmed", "reason": "Supported", "evidence": "Fact", "citation": {"documentName": "a.md"}}], [], "compatible", "supported_for_review"),
    ],
)
def test_decision_assessment_classifies_evidence_without_claiming_feasibility(
    impacts, conflicts, situation, expected
):
    assessment = cis._decision_assessment(impacts, conflicts, [], situation)
    assert assessment["outcome"] == expected
    assert assessment["human_review_required"] is True
    assert assessment["feasibility_established"] is False


def test_comparison_summary_exposes_evidence_readiness():
    summary = cis._scenario_summary(
        {
            "impact_map": [{"affected_item": "Policy A", "status": "confirmed"}],
            "risk_assessment": {"score": 2.0, "level": "moderate"},
            "limitations": [],
            "decision_assessment": {
                "evidence_sufficiency": "partial",
                "outcome": "requires_verification",
            },
        }
    )
    assert summary["evidence_sufficiency"] == "partial"
    assert summary["decision_outcome"] == "requires_verification"


def test_risk_scoring_deduplicates_impacts_and_excludes_evidence_uncertainty():
    direct = {
        "id": "IMP-001", "affected_item": "Project Nova", "impact_type": "project",
        "status": "confirmed", "confidence": "high", "conflict": False,
        "relationship_supported": True, "unresolved_assumptions": [],
    }
    duplicate = dict(direct, id="IMP-002")
    source = dict(direct, id="IMP-003", item_kind="evidence_source", affected_item="project_plan.pdf")
    unresolved = dict(direct, id="IMP-004", affected_item="Project Vega", status="unresolved")
    risk = cis.score_risk([direct, duplicate, source, unresolved], [], ["Capacity is complete"])
    # The same documented relationship is counted once, and the evidence
    # source never becomes an affected entity.
    assert risk["status_counts"] == {"confirmed": 1, "inferred": 0, "potential": 0, "unresolved": 1}
    assert risk["score"] > 0
    assert len(risk["contributions"]) == risk["factor_counts"]["applicable"]
    assert all(entry["affected_item"] != "project_plan.pdf" for entry in risk["contributions"])
    assert risk["evidence_confidence"] == "LOW"
    assert risk["evidence_uncertainty"]["unresolved_assumption_count"] == 1


def test_resource_conflict_does_not_assume_an_employee_or_free_capacity():
    row = RetrievedChunk(
        id="alloc-emp006",
        text=("Employee ID: EMP006\nEmployee Name: Alex Rivera\n"
              "Project: Project Phoenix\nAllocation: 100%\nStatus: Active"),
        filename="allocation.xlsx",
        path="allocation.xlsx",
        metadata={"document_title": "Project Allocation", "source_type": "data"},
    )
    unknown = cis._resource_conflict_analysis("Reassign an employee to a new project", [row])
    assert unknown["status"] == "UNABLE TO DETERMINE"
    assert not unknown["records"]

    named = cis._resource_conflict_analysis("Reassign employee EMP006 to a new project", [row])
    assert named["status"] == "POTENTIAL CONFLICT"
    assert named["records"][0]["allocation_percent"] == 100
    assert "does not prove reassignment is impossible" in named["explanation"]
    assert named["recorded_active_allocation_total_percent"] == 100
    assert named["allocation_total_is_complete"] is False


def test_unidentified_reassignment_keeps_emp003_as_unmatched_context():
    row = RetrievedChunk(
        id="alloc-emp003-phoenix",
        text=("Employee ID: EMP003\nEmployee Name: Sam Lee\nProject: Project Phoenix\n"
              "Role: ML Engineer\nAllocation: 100%\nStatus: Active\nEnd Date: 2026-11-30"),
        filename="project_allocation.xlsx", path="project_allocation.xlsx",
        metadata={"document_title": "Project Allocation", "source_type": "data", "sheet": "Sheet1", "row": 4},
    )
    result = cis._resource_conflict_analysis(
        "Reassign an unidentified employee from Project Phoenix to Project Orion", [row]
    )
    assert result["records"] == []
    assert result["status"] == "UNABLE TO DETERMINE"
    candidate = result["potentially_relevant_records"][0]
    assert candidate["employee_id"] == "EMP003"
    assert candidate["project"] == "Project Phoenix"
    assert candidate["allocation_percent"] == 100
    assert candidate["role"] == "ML Engineer"
    assert candidate["allocation_end"] == "2026-11-30"
    assert candidate["match_status"] == "unverified"
    assert any("skills" in item for item in result["missing_information"])
    assert any("milestones" in item and "deadlines" in item for item in result["missing_information"])


def test_vendor_project_context_cannot_confirm_employee_reassignment():
    chunk = RetrievedChunk(
        id="vendor-context",
        text=("Project Phoenix is supported by Acme Vendor Services. "
              "Project Orion is also listed in the vendor register."),
        filename="vendor_register.xlsx", path="vendor_register.xlsx",
        metadata={"document_title": "Vendor Register", "source_type": "data"},
    )
    elements = cis.ChangeElements(
        changes=["Reassign an employee from Project Phoenix to Project Orion"],
        entities=["Project Phoenix", "Project Orion"],
    )
    impacts, _ = cis.build_impact_map(
        elements, [chunk], conflicts=[],
        scenario="Reassign an employee from Project Phoenix to Project Orion",
    )
    project_impacts = [item for item in impacts if item["item_kind"] != "evidence_source"]
    assert project_impacts
    assert all(item["status"] != "confirmed" for item in project_impacts)
    assert all(item["relationship_supported"] is False for item in project_impacts)


def test_multiple_supporting_sources_do_not_add_separate_risk_contributions():
    first = {
        "id": "IMP-001", "affected_item": "Project Phoenix", "related_to": None,
        "impact_type": "project", "status": "confirmed", "confidence": "high",
        "relationship_supported": True,
    }
    second = dict(first, id="IMP-002", impact_type="system", citation={"documentName": "second.md"})
    supporting_source = dict(first, id="IMP-003", item_kind="evidence_source", affected_item="source.pdf")
    risk = cis.score_risk([first, second, supporting_source], [], [])
    # One documented entity relationship counts once. Risk contributions are
    # per assessed factor, never per supporting document.
    assert risk["status_counts"]["confirmed"] == 1
    assert all(entry["affected_item"] != "source.pdf" for entry in risk["contributions"])
    assessed = [
        factor for factor in risk["risk_factors"]
        if factor["applicable"] and factor["assessment_status"] == "assessed"
    ]
    assert risk["score"] == round(sum(factor["score_points"] for factor in assessed))


def test_unassessed_source_quality_is_not_promoted_to_evidence_confidence():
    row = RetrievedChunk(
        id="alloc-emp003",
        text="Employee ID: EMP003\nProject: Project Phoenix\nAllocation: 100%\nStatus: Active",
        filename="project_allocation.xlsx", path="project_allocation.xlsx",
        metadata={"source_type": "data"},
    )
    quality = cis._evidence_confidence_assessment(
        [{"id": "IMP-001", "item_kind": "business_entity", "relationship_supported": True,
          "status": "confirmed", "chunk_id": row.id}],
        [], [], [row], "Reassign employee EMP003", {"missing_information": []},
    )
    assert quality["label"] == "LOW"
    assert quality["dimensions"]["source_reliability"]["status"] == "unavailable"
    assert quality["dimensions"]["source_freshness"]["status"] == "unavailable"


def test_unsupported_graph_relationship_is_isolated_and_tree_lists_gap():
    impact = {
        "id": "IMP-001", "affected_item": "Project Phoenix", "impact_type": "project",
        "status": "unresolved", "relationship_supported": False,
        "reason": "Employee identity is not matched.", "citation": None,
    }
    record = {"employee_id": "EMP003", "project": "Project Phoenix", "evidence": "100% allocation",
              "citation": {"documentName": "project_allocation.xlsx"}}
    graph, tree = cis._impact_visuals("Reassign an employee", [impact], [record])
    assert graph["nodes"][-1]["label"] == "EMP003 · Project Phoenix allocation"
    assert graph["edges"] == []
    assert tree["direct_impacts"] == []
    assert tree["unresolved_relationships"] == [impact]


def test_missing_employee_identity_recommends_defer_pending_validation():
    assessment = cis._decision_assessment(
        [], [], [], "compatible", essential_identity_missing=True,
    )
    assert assessment["recommendation_code"] == "DEFER PENDING VALIDATION"
    assert "target employee" in assessment["recommendation"].lower()
    assert "skills" in assessment["recommendation"].lower()


def test_resource_analysis_parses_flattened_multiple_active_rows_and_dates():
    rows = [
        RetrievedChunk(
            id="alloc-emp006-alpha",
            text=("Employee ID: EMP006 Employee Name: Alex Rivera Project: Project Alpha "
                  "Allocation: 60% Status: Active Allocation Start: 2026-01-01 "
                  "Allocation End: 2026-06-30"),
            filename="project_allocation.xlsx", path="project_allocation.xlsx",
            metadata={"document_title": "Project Allocation", "source_type": "data"},
        ),
        RetrievedChunk(
            id="alloc-emp006-orion",
            text=("Employee ID: EMP006 Employee Name: Alex Rivera Project: Project Orion "
                  "Allocation: 40% Status: Active Allocation Start: 2026-03-01 "
                  "Allocation End: 2026-12-31"),
            filename="project_allocation.xlsx", path="project_allocation.xlsx",
            metadata={"document_title": "Project Allocation", "source_type": "data"},
        ),
    ]

    result = cis._resource_conflict_analysis(
        "Review reassignment of employee EMP006", rows
    )

    assert result["status"] == "POTENTIAL CONFLICT"
    assert [record["project"] for record in result["records"]] == [
        "Project Alpha", "Project Orion",
    ]
    assert [record["allocation_start"] for record in result["records"]] == [
        "2026-01-01", "2026-03-01",
    ]
    assert [record["allocation_end"] for record in result["records"]] == [
        "2026-06-30", "2026-12-31",
    ]
    assert result["recorded_active_allocation_total_percent"] == 100
    assert result["allocation_total_is_complete"] is False
    assert any("all active assignments" in item for item in result["missing_information"])


def test_unresolved_entity_never_adds_operational_risk():
    unresolved = {
        "id": "IMP-001", "affected_item": "Unknown project", "impact_type": "project",
        "status": "unresolved", "confidence": "low", "conflict": True,
    }
    risk = cis.score_risk([unresolved], [{"topic": "allocation", "sources": ["a", "b"]}], [])
    assert risk["operational_risk_score"] == 0
    assert risk["evidence_confidence"] == "LOW"


def test_extractor_only_entity_overlap_stays_inferred():
    chunk = RetrievedChunk(
        id="scenario-evidence",
        text="Project Atlas and Project Neptune use the retiring project service.",
        filename="project_register.md",
        path="project_register.md",
        metadata={"document_title": "Project Register"},
    )
    elements = cis.ChangeElements(
        changes=["Retire Project Atlas"],
        entities=["Project Atlas", "Project Neptune"],
    )
    impacts, _ = cis.build_impact_map(elements, [chunk], conflicts=[], scenario="Retire Project Atlas")
    neptune = next(item for item in impacts if item["affected_item"] == "Project Neptune")
    assert neptune["status"] == "inferred"
    assert "not explicitly named in the scenario" in neptune["reason"]


def test_conflicting_support_is_unresolved_and_source_is_separate():
    chunk = RetrievedChunk(
        id="policy-chunk",
        text="Remote Work Policy: reduce remote work to two days per week.",
        filename="remote_work_policy.md",
        path="remote_work_policy.md",
        metadata={"document_title": "Remote Work Policy"},
    )
    conflict = SimpleNamespace(topic="remote days", statements=[{"source": "remote_work_policy.md"}])
    elements = cis.ChangeElements(changes=["Reduce remote work to two days per week"], entities=["Remote Work Policy"])
    impacts, _ = cis.build_impact_map(elements, [chunk], conflicts=[conflict], scenario="Reduce remote work to two days per week for Remote Work Policy")
    business = [item for item in impacts if item["item_kind"] == "business_entity"]
    sources = [item for item in impacts if item["item_kind"] == "evidence_source"]
    assert business and all(item["status"] == "unresolved" for item in business)
    assert sources and all(item["item_kind"] == "evidence_source" for item in sources)
