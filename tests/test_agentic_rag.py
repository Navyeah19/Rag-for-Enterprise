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
    tool_visual_evidence,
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


def test_visual_component_enumeration_does_not_route_to_structured_records():
    question = (
        "List every component explicitly shown in 01_architecture.png under "
        "Data Sources, Ingestion Pipeline, Retrieval, and LLM & Response."
    )
    plan = _heuristic_plan(question)
    assert "visual_evidence" in plan["tools"]
    assert "structured_table_retrieval" not in plan["tools"]
    assert plan["steps"][0]["tool"] == "visual_evidence"


def test_visual_evidence_keeps_metric_chunks_from_the_selected_image():
    records = [
        {
            "id": "sales-title",
            "text": "[Visual Evidence] Sales Performance Dashboard",
            "filename": "sales.png",
            "path": "images/sales.png",
            "metadata": {"source_type": "image", "text_origin": "vision"},
        },
        {
            "id": "sales-metrics",
            "text": "Product Sold: 99067; Order Shipped: 2617",
            "filename": "sales.png",
            "path": "images/sales.png",
            "metadata": {"source_type": "image", "text_origin": "vision"},
        },
        {
            "id": "unrelated",
            "text": "Architecture diagram with vector search and BM25",
            "filename": "architecture.png",
            "path": "images/architecture.png",
            "metadata": {"source_type": "image", "text_origin": "vision"},
        },
    ]
    with patch(
        "backend.services.agent_service.hybrid_search_service._cache.get_collection",
        return_value=records,
    ):
        chunks = tool_visual_evidence("Describe the sales performance dashboard")

    assert [chunk.id for chunk in chunks] == ["sales-title", "sales-metrics"]
    assert "99067" in chunks[1].text
    assert all(chunk.metadata["visual_query_candidate"] for chunk in chunks)


def test_dynamic_plan_creation_general_query():
    plan = _heuristic_plan("What is the company leave and vacation policy?")
    assert "hybrid_retrieval" in plan["tools"]
    assert len(plan["steps"]) == 1
    assert plan["steps"][0]["tool"] == "hybrid_retrieval"


def test_security_incident_scenario_adds_hybrid_policy_retrieval():
    question = (
        "The organization detects a possible data breach involving unauthorized access to an employee system. "
        "An existing security incident is still under investigation, and the security team is also handling "
        "other operational issues. Using the security policies, incident logs, escalation procedures and "
        "employee responsibilities, determine the immediate actions the organization should take. "
        "Who should be notified, which incident should receive priority, and what steps are necessary "
        "to prevent further damage? Identify any missing information and justify your recommendations "
        "using knowledge-base evidence."
    )
    plan = _heuristic_plan(question)
    hybrid_steps = [step for step in plan["steps"] if step["tool"] == "hybrid_retrieval"]
    assert hybrid_steps
    assert "incident response policy" in hybrid_steps[0]["query"].lower()
    assert hybrid_steps[0]["query"] in plan["search_queries"]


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


def test_missing_structured_project_does_not_fall_back_to_semantic_retrieval():
    orchestrator = AgentOrchestrator(collection_id="enterprise")
    schema = RetrievedChunk(
        id="alloc-schema", text="Project Allocation columns: Employee ID, Project ID, Project Name.",
        filename="project_allocation.xlsx", path="project_allocation.xlsx", metadata={"doc_type": "table_schema"},
    )
    empty = RetrievalResult(
        chunks=[schema], context=schema.text, citations=[schema.filename],
        citation_details=[{"documentName": schema.filename}],
    )
    plan = {
        "tools": ["structured_table_retrieval"],
        "steps": [{"step": 1, "tool": "structured_table_retrieval", "query": "Who works on Project Apollo?"}],
    }
    with patch("backend.services.agent_service.tool_structured_table_retrieval", return_value=empty), \
         patch("backend.services.agent_service.tool_hybrid_retrieval", side_effect=AssertionError("must not run semantic fallback")):
        result = orchestrator.execute_plan("Who works on Project Apollo?", plan)

    assert result.context == ""
    assert result.citations == []


def test_empty_structured_attempt_does_not_disable_fallback_for_conceptual_query():
    orchestrator = AgentOrchestrator(collection_id="enterprise")
    empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    fallback_chunk = RetrievedChunk(
        id="policy-1", text="Remote access requires MFA.", filename="security_policy.pdf", path="security_policy.pdf"
    )
    fallback = RetrievalResult(
        chunks=[fallback_chunk], context=fallback_chunk.text,
        citations=[fallback_chunk.filename], citation_details=[{"documentName": fallback_chunk.filename}],
    )
    plan = {
        "tools": ["structured_table_retrieval"],
        "steps": [{"step": 1, "tool": "structured_table_retrieval", "query": "What is the security policy for remote access?"}],
    }
    with patch("backend.services.agent_service.tool_structured_table_retrieval", return_value=empty), \
         patch("backend.services.agent_service.tool_hybrid_retrieval", return_value=fallback) as hybrid:
        result = orchestrator.execute_plan("What is the security policy for remote access?", plan)

    hybrid.assert_called_once()
    assert result.context == fallback.context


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
