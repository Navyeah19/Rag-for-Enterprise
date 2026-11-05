"""
AI Planner — Dynamic retrieval planning for Agentic RAG.

Analyzes the user query and generates a multi-step retrieval plan selecting
the appropriate tools (vector_retrieval, bm25_retrieval, structured_table_retrieval,
structured_join, entity_grounding, visual_evidence, hybrid_retrieval, etc.).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from dotenv import load_dotenv
from backend.config import settings
from backend.services.llm_service import LLMError, generate_text, parse_json_response
from backend.services.query_requirements import analyze_query
from backend.services.structured_query_detector import detect_structured_intent

load_dotenv()
logger = logging.getLogger(__name__)

VALID_TOOLS = {
    "vector_retrieval",
    "bm25_retrieval",
    "structured_table_retrieval",
    "structured_join",
    "entity_grounding",
    "visual_evidence",
    "hybrid_retrieval",
    "employee_directory",
    "uploaded_pdfs",
    "enterprise_kb",
    "csv",
    "excel",
    "multi_document",
    "comparison",
}

DEFAULT_PLAN = {
    "tools": ["hybrid_retrieval"],
    "steps": [
        {
            "step": 1,
            "tool": "hybrid_retrieval",
            "query": "",
            "purpose": "Retrieve relevant enterprise evidence via hybrid search",
        }
    ],
    "search_queries": [],
    "needs_follow_up": False,
    "reasoning": "Default hybrid retrieval plan.",
}


def _extract_json(text: str) -> dict | None:
    """Extract JSON object from LLM response."""
    return parse_json_response(text)


def _heuristic_plan(question: str, session_id: str | None = None) -> dict[str, Any]:
    """Generate a dynamic multi-step retrieval plan based on query characteristics.

    Used when LLM planning is unavailable or for deterministic fast-path routing.
    No domain-specific entity names or filenames are hardcoded.
    """
    structured_intent = detect_structured_intent(question)
    requirements = analyze_query(question)
    from backend.services.query_routing import classify_query

    query_route = classify_query(question)
    is_visual = query_route in {"visual", "mixed"} or "visual" in requirements.requirements or bool(
        re.search(r"\b(?:floor|room|map|diagram|chart|located)\b|\bwhere\s+is\b", question, re.I)
    )
    has_join_intent = any(
        kw in question.lower()
        for kw in ("department", "location", "who works on", "team member", "assigned to", "manager", "role")
    )

    steps: list[dict[str, Any]] = []
    tools: list[str] = []

    if session_id:
        tools.append("uploaded_pdfs")
        steps.append({
            "step": len(steps) + 1,
            "tool": "uploaded_pdfs",
            "query": question,
            "purpose": "Search user-uploaded session documents",
        })

    if is_visual and query_route == "visual":
        # A visual enumeration (for example, listing labels in a diagram) is
        # not a request to enumerate rows from an unrelated spreadsheet.
        tools.extend(["visual_evidence", "hybrid_retrieval"])
        steps.extend([
            {
                "step": len(steps) + 1,
                "tool": "visual_evidence",
                "query": question,
                "purpose": "Retrieve visual diagram/layout/image evidence",
            },
            {
                "step": len(steps) + 1,
                "tool": "hybrid_retrieval",
                "query": question,
                "purpose": "Retrieve supporting text evidence via hybrid search",
            },
        ])
    elif structured_intent.structured:
        tools.extend(["structured_table_retrieval", "structured_join", "entity_grounding"])
        steps.append({
            "step": len(steps) + 1,
            "tool": "structured_table_retrieval",
            "query": question,
            "purpose": "Retrieve complete matching structured table rows without truncation",
        })
        if has_join_intent and "employee_project_allocations_for_id" not in structured_intent.hints:
            steps.append({
                "step": len(steps) + 1,
                "tool": "entity_grounding",
                "query": question,
                "purpose": "Exact-join related entities (directory, roles, departments) using stable keys",
            })
        # A question can require an authoritative incident-log lookup and
        # narrative security procedures at the same time. The structured route
        # is useful for incident IDs/statuses, but cannot supply the policy,
        # escalation, and employee-reporting instructions. Add a separate
        # hybrid pass so these passages reach the same grounded answer context.
        if (
            re.search(r"\b(?:security|incident|breach)\b", question, re.I)
            and re.search(r"\b(?:polic\w*|procedur\w*|escalat\w*|responsibilit\w*|immediate\s+actions?)\b", question, re.I)
        ):
            tools.append("hybrid_retrieval")
            steps.append({
                "step": len(steps) + 1,
                "tool": "hybrid_retrieval",
                "query": "Security incident response policy, incident log, escalation procedure, and employee reporting responsibilities",
                "purpose": "Retrieve policy and procedure evidence alongside structured incident records",
            })
        if is_visual:
            tools.append("visual_evidence")
            steps.append({
                "step": len(steps) + 1,
                "tool": "visual_evidence",
                "query": question,
                "purpose": "Retrieve visual location/floor-plan evidence",
            })
    elif is_visual:
        tools.extend(["visual_evidence", "hybrid_retrieval"])
        steps.append({
            "step": len(steps) + 1,
            "tool": "visual_evidence",
            "query": question,
            "purpose": "Retrieve visual diagram/layout/image evidence",
        })
        steps.append({
            "step": len(steps) + 1,
            "tool": "hybrid_retrieval",
            "query": question,
            "purpose": "Retrieve supporting text evidence via hybrid search",
        })
    else:
        tools.append("hybrid_retrieval")
        steps.append({
            "step": 1,
            "tool": "hybrid_retrieval",
            "query": question,
            "purpose": "Execute hybrid vector and BM25 retrieval with RRF and Cross-Encoder reranking",
        })

    return {
        "tools": list(dict.fromkeys(tools)),
        "steps": steps,
        "search_queries": list(dict.fromkeys(
            step.get("query") or question for step in steps
        )) or [question],
        "needs_follow_up": len(steps) > 1,
        "reasoning": f"Heuristic multi-step plan with {len(steps)} step(s) based on query requirements.",
    }


def create_retrieval_plan(
    question: str,
    session_id: str | None = None,
    available_sources: list[str] | None = None,
) -> dict:
    """
    Analyze the user question and produce a dynamic multi-step retrieval plan.

    Returns:
        {
            "tools": ["structured_table_retrieval", "entity_grounding", ...],
            "steps": [
                {
                    "step": 1,
                    "tool": "structured_table_retrieval",
                    "query": "...",
                    "purpose": "..."
                },
                ...
            ],
            "search_queries": ["refined query 1", ...],
            "needs_follow_up": bool,
            "reasoning": str,
        }
    """
    # Fast, deterministic heuristic planning for zero latency and accurate tool selection
    return _heuristic_plan(question, session_id)
