"""Change Impact & Risk Analyzer — service-level regressions.

All expectations are derived from the fixture corpus itself: whether an impact
is confirmed must follow from what the seeded documents actually say, never
from constants baked into the assertions. Retrieval runs fully offline over a
seeded BM25 cache (semantic search disabled), the LLM is faked or disabled,
and the service must stay read-only.
"""

import pytest

from backend.config import settings
from backend.services import change_impact_service as cis
from backend.services import entity_grounding, hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService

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
    # The remaining actions must not invent owners.
    assert all(action["owner"] == "Unassigned" or action["owner_evidence"] for action in actions)


# ── Missing evidence ─────────────────────────────────────────────────────────


def test_missing_evidence_stays_hypothetical_and_is_disclosed(impact_service):
    analysis = _analyze(
        impact_service,
        "What if we migrate Project Zeta to the Aurora platform?",
    )
    zeta = _by_item(analysis, "Project Zeta")
    assert zeta is not None
    assert zeta["status"] == "hypothetical"
    assert zeta["citation"] is None
    assert zeta["evidence"] is None
    aurora = _by_item(analysis, "Aurora")
    assert aurora is not None and aurora["status"] == "hypothetical"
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
    hypothetical = dict(confirmed, status="hypothetical", confidence="low")
    a = cis.score_risk([confirmed], [], [])
    b = cis.score_risk([hypothetical], [], [])
    assert a["score"] > b["score"] > 0


# ── Conflicting sources ──────────────────────────────────────────────────────


def test_conflicting_sources_flagged_and_penalized(impact_service, monkeypatch):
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
    # The penalty is visible in the echoed formula breakdown.
    assert analysis["risk_assessment"]["conflict_penalty_total"] == cis.CONFLICT_PENALTY * len(conflicting)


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
    assert risk["weights"]["severity"] == cis.SEVERITY
    manual = sum(entry["contribution"] for entry in risk["contributions"]) + risk["assumption_bonus"]
    assert risk["score"] == round(manual, 4)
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
    expected = (
        cis.SEVERITY["policy"] * cis.STATUS_WEIGHT["confirmed"] * cis.CONFIDENCE_WEIGHT["high"]
        + cis.SEVERITY["team"] * cis.STATUS_WEIGHT["inferred"] * cis.CONFIDENCE_WEIGHT["low"]
        + cis.CONFLICT_PENALTY
        + cis.ASSUMPTION_BONUS * min(1, cis.MAX_ASSUMPTION_BONUS_COUNT)
    )
    assert risk["score"] == round(expected, 4)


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
    assert comparison["ranking"] == sorted(comparison["ranking"], key=lambda label: scores[label])
    assert len(comparison["deltas"]) == 2
    for delta in comparison["deltas"]:
        assert delta["risk_score_delta"] == round(
            scores[delta["label"]] - scores["current"], 4
        )
    assert comparison["governance"]["human_approval_required"] is True


def test_comparison_requires_two_alternatives(impact_service):
    with pytest.raises(ValueError):
        cis.compare_change_scenarios("current", ["only-one"])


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
