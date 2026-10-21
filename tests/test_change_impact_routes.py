"""Route-level tests for the Change Impact & Risk Analyzer API.

Runs fully offline: seeded BM25 corpus instead of Pinecone, semantic search
disabled, no LLM. Verifies request validation, authentication, the response
contract (traceable impact table, documented risk formula, action checklist,
limitations), and that the endpoints stay advisory-only.
"""

import threading

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.services import entity_grounding, hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.security_service import get_current_user

from test_change_impact import (
    ATLAS_RECORD,
    POLICY_RECORD,
    ROSTER_RECORD,
)


@pytest.fixture()
def impact_client(tmp_path, monkeypatch):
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

    app.dependency_overrides[get_current_user] = lambda: {
        "id": "impact-tester", "username": "impact-tester", "role": "user"}
    try:
        with TestClient(app) as client:
            yield client
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        app.dependency_overrides.clear()
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def test_analyze_returns_full_contract(impact_client):
    response = impact_client.post(
        "/impact/analyze",
        json={"scenario": "We want to retire Project Atlas and the Atlas API integration."},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["analysis_id"].startswith("CIA-")
    assert payload["impact_table"], "fixture scenario must produce at least one impact"
    required_columns = {
        "affected_item", "reason", "evidence", "source_citation",
        "impact_type", "status", "confidence", "unresolved_assumptions",
    }
    for row in payload["impact_table"]:
        assert required_columns <= set(row)
        if row["status"] == "confirmed":
            assert row["source_citation"] and row["evidence"]
    assert payload["risk_assessment"]["formula"] == " ".join(
        payload["risk_assessment"]["formula"].split()
    )
    assert payload["action_checklist"][-1]["kind"] == "approval_gate"
    assert payload["limitations"]
    assert payload["governance"]["human_approval_required"] is True
    assert payload["governance"]["external_actions"] == []


def test_analyze_requires_scenario_or_document_versions(impact_client):
    response = impact_client.post("/impact/analyze", json={})
    assert response.status_code == 422


def test_analyze_rejects_blank_scenario(impact_client):
    response = impact_client.post("/impact/analyze", json={"scenario": "   "})
    assert response.status_code == 422


def test_analyze_requires_authentication(tmp_path, monkeypatch):
    cache = BM25CorpusCache(str(tmp_path / "bm25_corpus.json"))
    cache.replace_collection("enterprise", [POLICY_RECORD])
    changed = {"change_impact_use_semantic": False, "change_impact_use_llm": False}
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)
    monkeypatch.setattr(hs, "hybrid_search_service", HybridSearchService(cache))
    try:
        with TestClient(app) as client:
            response = client.post(
                "/impact/analyze", json={"scenario": "Retire Project Atlas."}
            )
            assert response.status_code in {401, 403}
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)


def test_compare_requires_two_alternatives(impact_client):
    response = impact_client.post(
        "/impact/compare",
        json={"current_scenario": "current", "alternatives": ["only one"]},
    )
    assert response.status_code == 422


def test_compare_returns_ranking_and_deltas(impact_client):
    response = impact_client.post(
        "/impact/compare",
        json={
            "current_scenario": "Reduce remote work to 2 days per week for Project Atlas.",
            "alternatives": [
                "Reduce remote work to 2 days per week for Project Atlas and its roster.",
                "Retire Project Atlas entirely.",
            ],
        },
    )
    assert response.status_code == 200
    payload = response.json()
    labels = [scenario["label"] for scenario in payload["scenarios"]]
    assert labels == ["current", "alternative_1", "alternative_2"]
    scores = {s["label"]: s["summary"]["risk_score"] for s in payload["scenarios"]}
    ranked = [scores[label] for label in payload["ranking"]]
    assert ranked == sorted(ranked)
    assert len(payload["deltas"]) == 2
    assert payload["governance"]["human_approval_required"] is True
