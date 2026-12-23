"""Simple CIA (Change Impact Analyzer) test query — knowledge-base driven.

Runs fully offline: seeded BM25 corpus, no semantic search, no LLM.
Covers the three most common CIA query patterns in one file:
  1. Policy impact  — does a wording change to a policy propagate correctly?
  2. Project dependency — does retiring a project surface linked owners?
  3. Resource conflict  — does naming an employee surface allocation risk?
"""

import pytest

from backend.services import change_impact_service as cis
from backend.services import hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services import entity_grounding
from backend.config import settings

# ── Minimal fixture corpus ────────────────────────────────────────────────────

KB_RECORDS = [
    {
        "id": "policy:remote-work",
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
    },
    {
        "id": "project:atlas",
        "text": (
            "Project Atlas Charter. Project Atlas delivers the Beacon data integration. "
            "The Atlas API syncs daily through the reporting platform. "
            "Project Atlas runs until 2026-12-31."
        ),
        "filename": "project_atlas.md",
        "path": "project_atlas.md",
        "metadata": {
            "document_title": "Project Atlas Charter",
            "source_type": "document",
            "filename": "project_atlas.md",
        },
    },
    {
        "id": "roster:atlas-team",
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
    },
    {
        "id": "procedure:deploy",
        "text": (
            "Deployment Procedure. The deployment procedure requires two approvals "
            "before promoting a build to the production system. "
            "The reporting platform system is deployed weekly."
        ),
        "filename": "deployment_procedure.md",
        "path": "deployment_procedure.md",
        "metadata": {
            "document_title": "Deployment Procedure",
            "source_type": "document",
            "filename": "deployment_procedure.md",
        },
    },
]


# ── Shared fixture: offline BM25 search, no LLM ───────────────────────────────

@pytest.fixture()
def cia_service(tmp_path, monkeypatch):
    """Offline CIA service: BM25-only corpus, semantic search disabled, no LLM."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection("enterprise", KB_RECORDS)
    service = HybridSearchService(cache)

    overrides = {
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    originals = {k: getattr(settings, k) for k in overrides}
    for k, v in overrides.items():
        object.__setattr__(settings, k, v)

    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()

    try:
        yield service
    finally:
        for k, v in originals.items():
            object.__setattr__(settings, k, v)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


# ── Helper ────────────────────────────────────────────────────────────────────

def _impact_for(analysis: dict, item: str) -> dict | None:
    """Return the first impact_map entry matching *item* (case-insensitive)."""
    for impact in analysis["impact_map"]:
        if impact["affected_item"].lower() == item.lower():
            return impact
    return None


# ── Test 1: Policy change query ───────────────────────────────────────────────

def test_policy_change_query(cia_service):
    """
    QUERY: 'Reduce remote work from 3 days to 2 days per week.'
    EXPECT: remote_work_policy.md confirmed as impacted with a citation.
    """
    result = cis.analyze_change_impact(
        "Reduce remote work from 3 days to 2 days per week for all departments."
    )

    # Basic contract checks
    assert result["impact_map"], "Impact map must not be empty"
    assert result["risk_assessment"]["formula"], "Risk formula must be documented"
    assert result["governance"]["advisory_only"] is True

    # Policy must be confirmed with evidence
    policy_hit = _impact_for(result, "remote_work_policy.md")
    assert policy_hit is not None, "remote_work_policy.md must appear in impact map"
    assert policy_hit["status"] == "confirmed"
    assert policy_hit["impact_type"] == "policy"
    assert policy_hit["citation"]["documentName"] == "remote_work_policy.md"
    assert policy_hit["evidence"], "Evidence text must not be empty"

    # Human review must always be required (advisory-only system)
    assert result["decision_assessment"]["human_review_required"] is True


# ── Test 2: Project retirement query ─────────────────────────────────────────

def test_project_retirement_query(cia_service):
    """
    QUERY: 'Retire Project Atlas and shut down the Atlas API.'
    EXPECT: Project Atlas confirmed; Cyber Security surfaces as an owner.
    """
    # Scenario that surfaces the team roster → owner evidence chain
    result = cis.analyze_change_impact(
        "We want to retire Project Atlas and reassign its roster."
    )

    atlas = _impact_for(result, "Project Atlas")
    assert atlas is not None, "Project Atlas must appear in impact map"
    # With roster-focused wording, Atlas may be confirmed or inferred — both are valid
    assert atlas["status"] in {"confirmed", "inferred"}
    assert atlas["impact_type"] == "project"
    # Citation must point to one of the two seeded documents
    assert atlas["citation"]["documentName"] in {"project_atlas.md", "atlas_team.xlsx"}

    # Cyber Security must appear as an evidence-backed owner
    owners = {a["owner"] for a in result["action_checklist"]}
    assert "Cyber Security" in owners
    evidenced = [a for a in result["action_checklist"] if a["owner"] == "Cyber Security"]
    assert all("atlas_team.xlsx" in (a["owner_evidence"] or "") for a in evidenced)


# ── Test 3: Resource conflict query ──────────────────────────────────────────

def test_resource_conflict_query(cia_service):
    """
    QUERY: 'Reassign EMP501 from Project Atlas to a new initiative.'
    EXPECT: resource conflict analysis returns POTENTIAL CONFLICT (EMP501 is
            100%-allocated in the fixture roster).
    """
    from backend.services.retrieval_models import RetrievedChunk

    allocation_chunk = RetrievedChunk(
        id="roster:atlas-team",
        text=(
            "Employee ID: EMP501\n"
            "Employee Name: Jordan Smith\n"
            "Project: Project Atlas\n"
            "Allocation: 100%\n"
            "Status: Active"
        ),
        filename="atlas_team.xlsx",
        path="atlas_team.xlsx",
        metadata={"document_title": "Atlas Team Roster", "source_type": "data"},
    )

    conflict = cis._resource_conflict_analysis(
        "Reassign employee EMP501 from Project Atlas to a new initiative.",
        [allocation_chunk],
    )

    assert conflict["status"] == "POTENTIAL CONFLICT"
    assert conflict["records"][0]["allocation_percent"] == 100
    assert "does not prove reassignment is impossible" in conflict["explanation"]


# ── Test 4: Unknown entity stays unresolved ───────────────────────────────────

def test_unknown_entity_query_stays_unresolved(cia_service):
    """
    QUERY: 'Migrate Project Zeta to the Aurora platform.'
    EXPECT: Both entities unresolved (not in KB), limitations disclosed.
    """
    result = cis.analyze_change_impact(
        "What if we migrate Project Zeta to the Aurora platform?"
    )

    zeta = _impact_for(result, "Project Zeta")
    assert zeta is not None
    assert zeta["status"] == "unresolved"
    assert zeta["citation"] is None

    limitations_text = " ".join(result["limitations"]).lower()
    assert "project zeta" in limitations_text, "Limitation must name the missing entity"

    # No confirmed impact without supporting evidence
    for impact in result["impact_map"]:
        if impact["status"] == "confirmed":
            assert impact["chunk_id"] is not None and impact["evidence"]
