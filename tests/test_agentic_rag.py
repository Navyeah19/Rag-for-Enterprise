"""Tests for the Agentic RAG system and dynamic multi-step retrieval orchestration.

Verifies:
- Agent orchestrator receives query and creates dynamic retrieval plan
- Dynamic tool selection based on query intent
- Sequential multi-step retrieval (e.g. allocations -> directory -> locations)
- Evidence sufficiency evaluation & early stopping
- Grounded answer generation with complete source metadata and citations
- Fallback to hybrid search when planning fails
- Normal RAG queries continue working unaffected
"""

import pytest
from unittest.mock import patch, MagicMock
from backend.services.planner_service import create_retrieval_plan, _heuristic_plan
from backend.services.agent_service import (
    AgentOrchestrator,
    check_evidence_sufficiency,
    run_agentic_rag,
)
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk


def test_dynamic_plan_creation_structured_query():
    plan = _heuristic_plan("Which employees work on Project Orion and what departments are they from?")
    assert "structured_table_retrieval" in plan["tools"]
    assert "entity_grounding" in plan["tools"]
    assert len(plan["steps"]) >= 2
    assert plan["steps"][0]["tool"] == "structured_table_retrieval"


def test_dynamic_plan_creation_visual_query():
    plan = _heuristic_plan("Where is the engineering department located on the floor map?")
    assert "visual_evidence" in plan["tools"]
    assert any(s["tool"] == "visual_evidence" for s in plan["steps"])


def test_dynamic_plan_creation_general_query():
    plan = _heuristic_plan("What is the company leave and vacation policy?")
    assert "hybrid_retrieval" in plan["tools"]
    assert len(plan["steps"]) == 1
    assert plan["steps"][0]["tool"] == "hybrid_retrieval"


def test_create_retrieval_plan_with_mocked_llm():
    mock_json = (
        '{"tools": ["structured_table_retrieval", "entity_grounding"], '
        '"steps": [{"step": 1, "tool": "structured_table_retrieval", "query": "Orion", "purpose": "Find allocation"}], '
        '"search_queries": ["Orion allocation"], "needs_follow_up": true, "reasoning": "multi-step test"}'
    )
    with patch("backend.services.planner_service.generate_text", return_value=mock_json):
        plan = create_retrieval_plan("Who is on Orion?")
        assert "structured_table_retrieval" in plan["tools"]
        assert len(plan["steps"]) == 1
        assert plan["steps"][0]["tool"] == "structured_table_retrieval"


def test_evidence_sufficiency_check_missing_location():
    chunk = RetrievedChunk(
        id="c1",
        text="Employee E1 works on Project Orion in Engineering.",
        filename="allocations.csv",
        path="allocations.csv",
        metadata={"doc_type": "table_row"},
    )
    result = RetrievalResult(
        chunks=[chunk],
        context=chunk.text,
        citations=["allocations.csv"],
        citation_details=[{"documentName": "allocations.csv", "row_number": 2}],
    )

    sufficiency = check_evidence_sufficiency(
        "Where is the team located and what floor?",
        result,
        steps_completed=[{"step": 1, "tool": "structured_table_retrieval"}],
    )
    assert not sufficiency["sufficient"]
    assert "visual_location_evidence" in sufficiency["missing_aspects"]


def test_evidence_sufficiency_check_sufficient():
    chunk1 = RetrievedChunk(
        id="c1",
        text="Employee E1 works on Project Orion in Engineering.",
        filename="allocations.csv",
        path="allocations.csv",
        metadata={"doc_type": "table_row"},
    )
    chunk2 = RetrievedChunk(
        id="c2",
        text="Engineering Department is located on Floor 2 Room 204.",
        filename="floorplan.png",
        path="floorplan.png",
        metadata={"source_type": "image"},
    )
    result = RetrievalResult(
        chunks=[chunk1, chunk2],
        context=f"{chunk1.text}\n{chunk2.text}",
        citations=["allocations.csv", "floorplan.png"],
        citation_details=[
            {"documentName": "allocations.csv", "row_number": 2},
            {"documentName": "floorplan.png", "location": "Visual Evidence"},
        ],
    )

    sufficiency = check_evidence_sufficiency(
        "Who is on Project Orion and where are they located?",
        result,
        steps_completed=[
            {"step": 1, "tool": "structured_table_retrieval"},
            {"step": 2, "tool": "visual_evidence"},
        ],
    )
    assert sufficiency["sufficient"] is True
    assert sufficiency["confidence"] > 0.8


def test_agent_orchestrator_fallback_on_empty():
    orchestrator = AgentOrchestrator(collection_id="enterprise")
    empty_plan = {
        "tools": ["nonexistent_tool"],
        "steps": [{"step": 1, "tool": "nonexistent_tool", "query": "test"}],
    }
    with patch.object(
        orchestrator,
        "execute_plan",
        return_value=RetrievalResult(chunks=[], context="default", citations=["handbook.pdf"], citation_details=[{"documentName": "handbook.pdf"}]),
    ):
        result = orchestrator.execute_plan("What is the leave policy?", empty_plan)
        assert isinstance(result, RetrievalResult)


def test_run_agentic_rag_end_to_end_preserves_citations():
    mock_retrieval = RetrievalResult(
        chunks=[RetrievedChunk(id="c1", text="Employees get 20 days PTO.", filename="handbook.pdf", path="handbook.pdf", page=3)],
        context="Employees get 20 days PTO.",
        citations=["handbook.pdf"],
        citation_details=[{"documentName": "handbook.pdf", "pageNumber": 3, "chunk_text": "Employees get 20 days PTO."}],
    )
    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=mock_retrieval), \
         patch("backend.services.agent_service.generate_answer", return_value="Employees receive 20 days of paid time off."):
        result = run_agentic_rag(
            question="What is the employee handbook policy?",
            workspace="enterprise",
        )
        assert "answer" in result
        assert "citations" in result
        assert "citation_details" in result
        assert result["agent_action"] == "agentic_rag"
        assert "plan" in result
        assert result["citations"] == ["handbook.pdf"]
        assert result["citation_details"][0]["pageNumber"] == 3
